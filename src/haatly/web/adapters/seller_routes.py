from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response

from haatly.web.adapters.account_routes import message
from haatly.web.adapters.bag_routes import covers_of
from haatly.web.adapters.context import Visit, VisitDep
from haatly.web.adapters.forms import Form, form_of, paise_of
from haatly.web.adapters.internal import ApiFailure
from haatly.web.adapters.render import html, redirect

router = APIRouter(include_in_schema=False)
OPEN_PICKUPS = ("placed", "accepted", "ready")
commerce = APIRouter(include_in_schema=False)
LOW = 3
NAV = (
    ("/seller", "Overview"),
    ("/seller/products", "Products"),
    ("/seller/pickups", "Pickup orders"),
    ("/seller/requests", "Product requests"),
    ("/seller/visits", "Visits"),
    ("/seller/stock", "Stock"),
    ("/seller/orders", "Orders"),
    ("/seller/returns", "Returns"),
    ("/seller/members", "Members"),
    ("/seller/reviews", "Reviews"),
    ("/seller/trade", "Trade with stores"),
    ("/seller/payouts", "Payouts"),
    ("/seller/store", "Store"),
)


STORE_KINDS = (
    ("retailer", "Retailer", "I sell to customers"),
    ("wholesaler", "Wholesaler", "I sell in bulk to other stores"),
    ("manufacturer", "Manufacturer", "I make or weave the goods"),
)


async def my_store(visit: Visit) -> dict[str, Any] | None:
    visit.require()
    return visit.store


def seller_page(visit: Visit, current: str, **values: Any) -> dict[str, Any]:
    nav = [item for item in NAV if visit.checkout or item[0] in COMMERCE_FREE]
    return visit.page(nav=nav, current=current, store=visit.store, **values)


COMMERCE_FREE = {
    "/seller",
    "/seller/products",
    "/seller/pickups",
    "/seller/requests",
    "/seller/visits",
    "/seller/members",
    "/seller/reviews",
    "/seller/trade",
    "/seller/store",
}


async def guard(visit: Visit) -> Response | None:
    if await my_store(visit) is None:
        return redirect("/sell")
    return None


@router.get("/sell")
async def sell_page(request: Request, visit: VisitDep) -> Response:
    visit.require()
    if await my_store(visit) is not None:
        return redirect("/seller")
    return html(request, "seller/open.html", visit.page(error="", values={}, kinds=STORE_KINDS))


@router.post("/sell")
async def open_store(request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    body = {
        "name": form.get("name"),
        "slug": form.get("slug").lower(),
        "kinds": form.all("kinds") or ["retailer"],
    }
    try:
        created = await visit.api.write("POST", "/stores", body, key=form.get("form_key"))
    except ApiFailure as failure:
        context = visit.page(error=message(failure), values=body, kinds=STORE_KINDS)
        return html(request, "seller/open.html", context, status=400)
    flash = (
        "store_created"
        if created and created.get("status") == "active"
        else "store_created_pending"
    )
    return redirect("/seller/products/new?first=1", flash=flash, cookies=visit.api.set_cookies)


@router.get("/seller")
async def dashboard(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    members = await visit.api.every_or_none("/seller/members")
    pending = [m for m in members if m["status"] == "pending"]
    to_ship: list[Any] = []
    low: list[Any] = []
    statement = None
    if visit.checkout:
        orders = await visit.api.maybe("/seller/orders", {"limit": 100}) or {"items": []}
        to_ship = [o for o in orders["items"] if o["status"] == "paid"]
        low = [s for s in await visit.api.maybe("/seller/stock") or [] if s["available"] <= LOW]
        statement = await visit.api.maybe("/seller/payouts")
    products = await visit.api.maybe("/seller/products") or []
    attention = await visit.api.maybe("/seller/attention") or {}
    pickups = [
        p for p in await visit.api.maybe("/seller/pickups") or [] if p["status"] in OPEN_PICKUPS
    ]
    context = seller_page(
        visit,
        "/seller",
        attention=attention,
        pickups=pickups[:6],
        pending=pending,
        to_ship=to_ship,
        low=low,
        statement=statement,
        products=products,
    )
    return html(request, "seller/dashboard.html", context)


@router.get("/seller/store")
async def store_settings(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    location = await visit.api.maybe("/seller/store/location")
    photos = await visit.api.maybe("/seller/store/photos") or []
    error = request.query_params.get("error", "")
    context = seller_page(
        visit,
        "/seller/store",
        location=location,
        photos=photos,
        error=error,
        kinds=STORE_KINDS,
    )
    return html(request, "seller/store.html", context)


def store_body(form: Form) -> dict[str, Any]:
    benefits = [line.strip() for line in form.get("benefits").splitlines() if line.strip()]
    return {
        "name": form.get("name"),
        "description": form.get("description") or form.get("name"),
        "kinds": form.all("kinds") or ["retailer"],
        "address_line": form.get("address_line"),
        "city": form.get("city"),
        "phone": form.get("phone").replace(" ", "").removeprefix("+91"),
        "opening_hours": form.get("opening_hours"),
        "benefits": benefits[:8],
        "min_order_note": form.get("min_order_note"),
        "is_published": form.checked("is_published"),
        "price_visibility": form.get("price_visibility") or "members",
    }


@router.post("/seller/store")
async def save_store(request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    try:
        await visit.api.write("PATCH", "/seller/store", store_body(form))
    except ApiFailure as failure:
        return redirect(f"/seller/store?error={failure.code}")
    pin = form.get("pin_code")
    if pin:
        location = {
            "pin_code": pin,
            "delivery_radius_km": max(1, min(100, form.number("delivery_radius_km", 10))),
        }
        try:
            await visit.api.write("PUT", "/seller/store/location", location)
        except ApiFailure:
            return redirect("/seller/store?error=location")
    return redirect("/seller/store", flash="saved")


@router.post("/seller/store/photos/{image_id}/delete")
async def delete_store_photo(image_id: UUID, visit: VisitDep) -> Response:
    visit.require()
    await visit.api.write("DELETE", f"/seller/images/{image_id}")
    return redirect("/seller/store#photos", flash="removed")


@router.get("/seller/products")
async def products(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    found = await visit.api.get("/seller/products")
    ids = [p["id"] for p in found]
    covers = await covers_of(visit, ids)
    levels: dict[str, Any] = {}
    if visit.checkout:
        stock = await visit.api.maybe("/seller/stock") or []
        levels = {row["variant_id"]: row for row in stock}
    context = seller_page(visit, "/seller/products", products=found, covers=covers, levels=levels)
    return html(request, "seller/products.html", context)


@router.get("/seller/products/new")
async def new_product_page(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    context = seller_page(visit, "/seller/products", error="", values={})
    return html(request, "seller/new_product.html", context)


def product_body(form: Form) -> dict[str, Any]:
    return {
        "title": form.get("title"),
        "description": form.get("description"),
        "visibility": form.get("visibility") or "public",
        "category": form.get("category") or "other",
        "fabric": form.get("fabric") or None,
    }


@router.post("/seller/products/new")
async def create_product(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    form = await form_of(request)
    body = product_body(form)
    price = paise_of(form.get("price"))
    if form.get("price") and price is None:
        context = seller_page(
            visit, "/seller/products", error="Enter a price like 1499 or 1499.50.", values=body
        )
        return html(request, "seller/new_product.html", context, status=400)
    try:
        created = await visit.api.write("POST", "/seller/products", body)
    except ApiFailure as failure:
        context = seller_page(visit, "/seller/products", error=message(failure), values=body)
        return html(request, "seller/new_product.html", context, status=400)
    back = f"/seller/products/{created['id']}"
    if price is None:
        return redirect(back, flash="saved")
    option = {"label": form.get("label") or "Standard", "price_paise": price}
    try:
        await visit.api.write("POST", f"/seller/products/{created['id']}/variants", option)
        if form.checked("publish"):
            await visit.api.write("PATCH", back, {"status": "active"})
    except ApiFailure as failure:
        return redirect(f"{back}?error={failure.code}")
    return redirect(f"{back}#images", flash="saved")


@router.get("/seller/products/{product_id}")
async def edit_product(product_id: UUID, request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    product = await visit.api.maybe(f"/seller/products/{product_id}")
    if product is None:
        return html(request, "errors/404.html", visit.page(), status=404)
    images = await visit.api.get(f"/seller/products/{product_id}/images")
    levels: dict[str, Any] = {}
    if visit.checkout:
        stock = await visit.api.maybe("/seller/stock") or []
        levels = {level["variant_id"]: level for level in stock}
    error = request.query_params.get("error", "")
    wholesale = {
        terms["variant_id"]: terms for terms in await visit.api.maybe("/seller/wholesale") or []
    }
    context = seller_page(
        visit,
        "/seller/products",
        product=product,
        images=images,
        levels=levels,
        error=error,
        wholesale=wholesale,
    )
    return html(request, "seller/product.html", context)


@router.post("/seller/products/{product_id}")
async def save_product(product_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    body = product_body(form) | {"status": form.get("status") or None}
    body = {key: value for key, value in body.items() if value is not None or key == "fabric"}
    try:
        await visit.api.write("PATCH", f"/seller/products/{product_id}", body)
    except ApiFailure as failure:
        return redirect(f"/seller/products/{product_id}?error={failure.code}")
    return redirect(f"/seller/products/{product_id}", flash="saved")


PRODUCT_STATUSES = frozenset({"draft", "active", "archived"})


@router.post("/seller/products/{product_id}/status")
async def set_product_status(product_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    wanted = form.get("status")
    if wanted not in PRODUCT_STATUSES:
        return redirect(f"/seller/products/{product_id}?error=validation_error")
    try:
        await visit.api.write("PATCH", f"/seller/products/{product_id}", {"status": wanted})
    except ApiFailure as failure:
        return redirect(f"/seller/products/{product_id}?error={failure.code}")
    return redirect(f"/seller/products/{product_id}", flash="saved")


def variant_body(form: Form) -> dict[str, Any]:
    return {
        "label": form.get("label") or form.get("size") or "Standard",
        "price_paise": paise_of(form.get("price")),
        "size": form.get("size") or None,
        "colour": form.get("colour") or None,
    }


@router.post("/seller/products/{product_id}/variants")
async def add_variant(product_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    body = variant_body(form)
    try:
        await visit.api.write("POST", f"/seller/products/{product_id}/variants", body)
    except ApiFailure as failure:
        return redirect(f"/seller/products/{product_id}?error={failure.code}")
    return redirect(f"/seller/products/{product_id}", flash="saved")


@router.post("/seller/variants/{variant_id}")
async def save_variant(variant_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    body = variant_body(form) | {"status": form.get("status") or "active"}
    back = f"/seller/products/{form.get('product_id')}"
    try:
        await visit.api.write("PATCH", f"/seller/variants/{variant_id}", body)
    except ApiFailure as failure:
        return redirect(f"{back}?error={failure.code}")
    return redirect(back, flash="saved")


@commerce.post("/seller/variants/{variant_id}/stock")
async def change_stock(variant_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    kind = "write-downs" if form.get("kind") == "write_down" else "receipts"
    back = form.get("back") or "/seller/stock"
    body = {"quantity": form.number("quantity")}
    try:
        await visit.api.write(
            "POST", f"/seller/variants/{variant_id}/stock/{kind}", body, key=form.get("form_key")
        )
    except ApiFailure as failure:
        return redirect(f"{back}?error={failure.code}")
    return redirect(back, flash="saved")


@router.post("/seller/products/{product_id}/images/{image_id}/move")
async def move_image(
    product_id: UUID, image_id: UUID, request: Request, visit: VisitDep
) -> Response:
    visit.require()
    form = await form_of(request)
    images = await visit.api.get(f"/seller/products/{product_id}/images")
    order = [image["id"] for image in images]
    if str(image_id) not in order:
        return redirect(f"/seller/products/{product_id}")
    index = order.index(str(image_id))
    target = index - 1 if form.get("direction") == "left" else index + 1
    if 0 <= target < len(order):
        order[index], order[target] = order[target], order[index]
        await visit.api.write(
            "PUT", f"/seller/products/{product_id}/images/order", {"image_ids": order}
        )
        return redirect(f"/seller/products/{product_id}#images", flash="saved")
    return redirect(f"/seller/products/{product_id}#images")


@router.post("/seller/products/{product_id}/images/{image_id}/delete")
async def delete_image(product_id: UUID, image_id: UUID, visit: VisitDep) -> Response:
    visit.require()
    await visit.api.write("DELETE", f"/seller/images/{image_id}")
    return redirect(f"/seller/products/{product_id}#images", flash="removed")


@commerce.get("/seller/stock")
async def stock(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    levels = {level["variant_id"]: level for level in await visit.api.get("/seller/stock")}
    rows = []
    for product in await visit.api.get("/seller/products"):
        for variant in product["variants"]:
            level = levels.get(variant["id"], {"available": 0, "on_hand": 0, "held": 0})
            rows.append({"product": product, "variant": variant, "level": level})
    rows.sort(key=lambda row: row["level"]["available"])
    error = request.query_params.get("error", "")
    context = seller_page(visit, "/seller/stock", rows=rows, low=LOW, error=error)
    return html(request, "seller/stock.html", context)


@commerce.get("/seller/orders")
async def orders(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    params: dict[str, Any] = {"limit": 50}
    if request.query_params.get("after"):
        params["after"] = request.query_params["after"]
    page = await visit.api.get("/seller/orders", params)
    wanted = request.query_params.get("status", "")
    items = [o for o in page["items"] if not wanted or o["status"] == wanted]
    context = seller_page(visit, "/seller/orders", items=items, page=page, wanted=wanted)
    return html(request, "seller/orders.html", context)


@commerce.get("/seller/orders/{order_id}")
async def order(order_id: UUID, request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    found = await visit.api.maybe(f"/orders/{order_id}")
    if found is None:
        return html(request, "errors/404.html", visit.page(), status=404)
    events = await visit.api.maybe(f"/orders/{order_id}/events") or []
    payment = await visit.api.maybe(f"/orders/{order_id}/payment")
    returned = await visit.api.maybe(f"/orders/{order_id}/return")
    error = request.query_params.get("error", "")
    context = seller_page(
        visit,
        "/seller/orders",
        order=found,
        events=events,
        payment=payment,
        returned=returned,
        error=error,
    )
    return html(request, "seller/order.html", context)


@commerce.post("/seller/orders/{order_id}/{action}")
async def order_action(order_id: UUID, action: str, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    back = f"/seller/orders/{order_id}"
    key = form.get("form_key")
    try:
        if action in {"ship", "deliver"}:
            await visit.api.write("POST", f"/seller/orders/{order_id}/{action}", key=key)
        elif action == "refund":
            amount = paise_of(form.get("amount"))
            body = {"amount_paise": amount, "reason": form.get("reason") or "seller_refund"}
            await visit.api.write("POST", f"/seller/orders/{order_id}/refunds", body, key=key)
    except ApiFailure as failure:
        return redirect(f"{back}?error={failure.code}")
    return redirect(back, flash="done")


@commerce.get("/seller/returns")
async def returns(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    found = await visit.api.get("/seller/returns")
    return html(request, "seller/returns.html", seller_page(visit, "/seller/returns", items=found))


@commerce.post("/seller/returns/{return_id}/{action}")
async def return_action(
    return_id: UUID, action: str, request: Request, visit: VisitDep
) -> Response:
    visit.require()
    form = await form_of(request)
    if action in {"approve", "reject", "receive"}:
        try:
            await visit.api.write(
                "POST", f"/seller/returns/{return_id}/{action}", key=form.get("form_key")
            )
        except ApiFailure:
            return redirect("/seller/returns")
    return redirect("/seller/returns", flash="done")


async def members_view(request: Request, visit: Visit, link: str) -> Response:
    found = {"items": await visit.api.every("/seller/members")}
    invitations = await visit.api.get("/seller/invitations", {"limit": 100})
    context = seller_page(
        visit,
        "/seller/members",
        members=found["items"],
        invitations=invitations["items"],
        link=link,
    )
    return html(request, "seller/members.html", context)


@router.get("/seller/members")
async def members(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    return await members_view(request, visit, "")


MAX_MEMBER_DAYS = 3650


def member_days(form: Form) -> int | None:
    days = form.number("member_days", 0)
    return min(days, MAX_MEMBER_DAYS) if days > 0 else None


@router.post("/seller/members/{membership_id}/{action}")
async def member_action(
    request: Request, membership_id: UUID, action: str, visit: VisitDep
) -> Response:
    visit.require()
    form = await form_of(request)
    path = f"/seller/members/{membership_id}"
    calls = {
        "approve": ("POST", f"{path}/approve", {"member_days": member_days(form)}),
        "block": ("POST", f"{path}/block", None),
        "term": ("PUT", f"{path}/term", {"member_days": member_days(form)}),
        "remove": ("DELETE", path, None),
    }
    if action not in calls:
        return redirect("/seller/members")
    method, target, body = calls[action]
    try:
        await visit.api.write(method, target, body)
    except ApiFailure:
        return redirect("/seller/members")
    return redirect("/seller/members", flash="done")


@router.post("/seller/invitations")
async def invite(request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    body = {
        "label": form.get("label") or "Invitation",
        "expires_in_days": max(1, min(30, form.number("days", 7))),
        "member_days": member_days(form),
    }
    issued = await visit.api.write("POST", "/seller/invitations", body)
    await my_store(visit)
    link = f"{visit.settings.public_origin}/join?token={issued['token']}"
    return await members_view(request, visit, link)


@router.post("/seller/invitations/{invitation_id}/revoke")
async def revoke(invitation_id: UUID, visit: VisitDep) -> Response:
    visit.require()
    await visit.api.write("POST", f"/seller/invitations/{invitation_id}/revoke")
    return redirect("/seller/members", flash="done")


@commerce.get("/seller/payouts")
async def payouts(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    statement = await visit.api.get("/seller/payouts")
    context = seller_page(visit, "/seller/payouts", statement=statement)
    return html(request, "seller/payouts.html", context)
