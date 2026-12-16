from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response

from haatly.web.adapters.context import Visit, VisitDep
from haatly.web.adapters.forms import form_of, paise_of
from haatly.web.adapters.internal import ApiFailure
from haatly.web.adapters.render import html, redirect
from haatly.web.adapters.review_routes import failure_text
from haatly.web.adapters.seller_routes import STORE_KINDS, guard, seller_page

router = APIRouter(include_in_schema=False)
FAILURES = {
    "not_connected": "Connect with this store first. They must accept your request.",
    "already_connected": "You already asked this store, or they asked you.",
    "wrong_state": "That cannot be done any more. The page shows the latest status.",
    "invalid": "Check the quantities: each line must meet the store's minimum order.",
    "validation_error": "Check the details and try again.",
}
UNPUBLISHED = dict.fromkeys(
    ("description", "address_line", "phone", "opening_hours", "min_order_note"), ""
)
KIND_FILTERS = (("", "All types"), *((value, label) for value, label, _ in STORE_KINDS))


def error_of(request: Request) -> str:
    code = request.query_params.get("error", "")
    return FAILURES.get(code, "Something went wrong. Try again." if code else "")


def link_states(connections: list[dict[str, Any]], mine: str) -> dict[str, str]:
    states = {}
    for item in connections:
        other = item["to_store_id"] if item["from_store_id"] == mine else item["from_store_id"]
        if item["status"] == "pending":
            states[other] = "sent" if item["from_store_id"] == mine else "incoming"
        else:
            states[other] = item["status"]
    return states


async def page(request: Request, visit: Visit, template: str, **values: Any) -> Response:
    context = seller_page(visit, "/seller/trade", error=error_of(request), **values)
    return html(request, template, context)


@router.get("/seller/trade")
async def trade_home(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    mine = str(visit.store["id"]) if visit.store else ""
    kind = request.query_params.get("kind", "")
    q = request.query_params.get("q", "").strip()[:80]
    found = await visit.api.maybe("/stores", {"kind": kind, "q": q}) or []
    connections = await visit.api.get("/seller/trade/connections")
    return await page(
        request,
        visit,
        "seller/trade.html",
        stores=[store for store in found if store["id"] != mine],
        states=link_states(connections, mine),
        incoming=[c for c in connections if c["status"] == "pending" and c["to_store_id"] == mine],
        connected=[c for c in connections if c["status"] == "accepted"],
        kind=kind,
        q=q,
        kinds=KIND_FILTERS,
    )


async def profile_of(visit: Visit, store_id: UUID | str) -> dict[str, Any] | None:
    found: dict[str, Any] | None = await visit.api.maybe(f"/stores/{store_id}")
    if found is not None:
        return found
    partner = await visit.api.maybe(f"/seller/trade/stores/{store_id}")
    return None if partner is None else {**UNPUBLISHED, **partner}


@router.get("/seller/trade/stores/{store_id}")
async def business(store_id: UUID, request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    profile = await profile_of(visit, store_id)
    if profile is None:
        return html(request, "errors/404.html", visit.page(), status=404)
    mine = str(visit.store["id"]) if visit.store else ""
    connections = await visit.api.get("/seller/trade/connections")
    state = link_states(connections, mine).get(str(store_id), "")
    terms = (
        await visit.api.maybe(f"/seller/trade/stores/{store_id}/terms")
        if state == "accepted"
        else None
    )
    photos = await visit.api.maybe(f"/stores/{store_id}/photos") or []
    book = await visit.api.get(f"/seller/trade/stores/{store_id}/reviews")
    return await page(
        request,
        visit,
        "seller/business.html",
        profile=profile,
        state=state,
        terms=terms or [],
        photos=photos,
        mine=mine == str(store_id),
        book=book,
        review_error=failure_text(request.query_params.get("review_error", "")),
    )


async def act(visit: Visit, method: str, path: str, back: str, body: Any = None) -> Response:
    visit.require()
    try:
        await visit.api.write(method, path, body)
    except ApiFailure as failure:
        return redirect(f"{back}{'&' if '?' in back else '?'}error={failure.code}")
    return redirect(back, flash="done")


@router.post("/seller/trade/stores/{store_id}/connect")
async def connect(store_id: UUID, request: Request, visit: VisitDep) -> Response:
    form = await form_of(request)
    body = {"to_store_id": str(store_id), "note": form.get("note")}
    back = form.get("back") or f"/seller/trade/stores/{store_id}"
    back = back if back.startswith("/seller/trade") else "/seller/trade"
    return await act(visit, "POST", "/seller/trade/connections", back, body)


@router.post("/seller/trade/connections/{connection_id}/accept")
async def accept(connection_id: UUID, visit: VisitDep) -> Response:
    path = f"/seller/trade/connections/{connection_id}/accept"
    return await act(visit, "POST", path, "/seller/trade")


@router.post("/seller/trade/connections/{connection_id}/decline")
async def decline(connection_id: UUID, visit: VisitDep) -> Response:
    path = f"/seller/trade/connections/{connection_id}/decline"
    return await act(visit, "POST", path, "/seller/trade")


@router.post("/seller/trade/stores/{store_id}/enquire")
async def enquire(store_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    body = {"to_store_id": str(store_id), "subject": form.get("subject"), "body": form.get("body")}
    try:
        created = await visit.api.write("POST", "/seller/trade/enquiries", body)
    except ApiFailure as failure:
        return redirect(f"/seller/trade/stores/{store_id}?error={failure.code}")
    return redirect(f"/seller/trade/enquiries/{created['id']}", flash="done")


@router.get("/seller/trade/enquiries")
async def enquiries(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    items = await visit.api.get("/seller/trade/enquiries")
    return await page(request, visit, "seller/enquiries.html", items=items)


@router.get("/seller/trade/enquiries/{enquiry_id}")
async def thread(enquiry_id: UUID, request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    item = await visit.api.maybe(f"/seller/trade/enquiries/{enquiry_id}")
    if item is None:
        return html(request, "errors/404.html", visit.page(), status=404)
    mine = str(visit.store["id"]) if visit.store else ""
    other = item["to_store_id"] if item["from_store_id"] == mine else item["from_store_id"]
    profile = await profile_of(visit, other) or {"name": "The other store"}
    return await page(
        request, visit, "seller/enquiry.html", item=item, mine=mine, other=profile, other_id=other
    )


@router.post("/seller/trade/enquiries/{enquiry_id}/reply")
async def reply(enquiry_id: UUID, request: Request, visit: VisitDep) -> Response:
    form = await form_of(request)
    back = f"/seller/trade/enquiries/{enquiry_id}"
    path = f"/seller/trade/enquiries/{enquiry_id}/messages"
    return await act(visit, "POST", path, back, {"body": form.get("body")})


@router.post("/seller/trade/stores/{store_id}/order")
async def place(store_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    lines = []
    for key, values in form.values.items():
        if key.startswith("qty-") and values and values[0].strip().isdigit():
            quantity = int(values[0].strip())
            if quantity > 0:
                lines.append({"variant_id": key.removeprefix("qty-"), "quantity": quantity})
    if not lines:
        return redirect(f"/seller/trade/stores/{store_id}?error=invalid")
    body = {"seller_store_id": str(store_id), "lines": lines, "note": form.get("note")}
    try:
        await visit.api.write("POST", "/seller/trade/orders", body)
    except ApiFailure as failure:
        return redirect(f"/seller/trade/stores/{store_id}?error={failure.code}")
    return redirect("/seller/trade/orders", flash="bulk_placed")


@router.get("/seller/trade/orders")
async def orders(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    mine = str(visit.store["id"]) if visit.store else ""
    items = await visit.api.get("/seller/trade/orders")
    return await page(
        request,
        visit,
        "seller/bulk_orders.html",
        incoming=[o for o in items if o["seller_store_id"] == mine],
        outgoing=[o for o in items if o["buyer_store_id"] == mine],
    )


async def step(order_id: UUID, request: Request, visit: Visit, name: str) -> Response:
    form = await form_of(request)
    body: dict[str, Any] = {"reply": form.get("reply")}
    if name == "quote":
        body["total_paise"] = paise_of(form.get("total"))
    path = f"/seller/trade/orders/{order_id}/{name}"
    return await act(visit, "POST", path, "/seller/trade/orders", body)


@router.post("/seller/trade/orders/{bulk_order_id}/quote")
async def quote(bulk_order_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await step(bulk_order_id, request, visit, "quote")


@router.post("/seller/trade/orders/{bulk_order_id}/accept")
async def accept_order(bulk_order_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await step(bulk_order_id, request, visit, "accept")


@router.post("/seller/trade/orders/{bulk_order_id}/decline")
async def decline_order(bulk_order_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await step(bulk_order_id, request, visit, "decline")


@router.post("/seller/trade/orders/{bulk_order_id}/dispatch")
async def dispatch(bulk_order_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await step(bulk_order_id, request, visit, "dispatch")


@router.post("/seller/trade/orders/{bulk_order_id}/complete")
async def complete(bulk_order_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await step(bulk_order_id, request, visit, "complete")


@router.post("/seller/trade/orders/{bulk_order_id}/cancel")
async def cancel(bulk_order_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await step(bulk_order_id, request, visit, "cancel")


@router.post("/seller/variants/{variant_id}/wholesale")
async def save_terms(variant_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    product_id = form.uuid("product_id")
    back = f"/seller/products/{product_id}#options" if product_id else "/seller/products"
    price = paise_of(form.get("wholesale_price"))
    if form.get("remove") or price is None:
        return await act(visit, "DELETE", f"/seller/variants/{variant_id}/wholesale", back)
    body = {"price_paise": price, "min_quantity": max(1, form.number("min_quantity", 1))}
    return await act(visit, "PUT", f"/seller/variants/{variant_id}/wholesale", back, body)
