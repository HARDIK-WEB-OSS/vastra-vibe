from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response

from haatly.web.adapters.context import Visit, VisitDep
from haatly.web.adapters.forms import form_of
from haatly.web.adapters.internal import ApiFailure
from haatly.web.adapters.render import fragment, html, redirect

router = APIRouter(include_in_schema=False)
COVER_BATCH = 60
STORE_LIMIT = 100
PICKUP_FAILURES = {
    "members_only": "Only members of this store can order for pickup. Ask to join first.",
    "invalid": "Something in your bag can no longer be ordered. Remove it and try again.",
}


def wants_fragment(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


async def covers_of(visit: Visit, product_ids: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    unique = list(dict.fromkeys(product_ids))
    for start in range(0, len(unique), COVER_BATCH):
        batch = [("product", pid) for pid in unique[start : start + COVER_BATCH]]
        found |= await visit.api.maybe("/products/covers", batch) or {}
    return found


async def member_stores(visit: Visit) -> set[str]:
    mine = await visit.api.every_or_none("/me/memberships")
    return {m["store_id"] for m in mine if m["status"] == "active"}


async def bag_context(visit: Visit, error: str = "") -> dict[str, Any]:
    groups = await visit.api.get("/me/cart")
    ids = [line["product_id"] for group in groups for line in group["lines"]]
    count = sum(line["quantity"] for group in groups for line in group["lines"])
    visit.bag = count
    return visit.page(
        groups=groups,
        covers=await covers_of(visit, ids),
        total=sum(group["total_paise"] for group in groups),
        count=count,
        members=await member_stores(visit),
        error=error,
    )


async def bag_answer(request: Request, visit: Visit, flash: str, error: str = "") -> Response:
    if wants_fragment(request):
        context = await bag_context(visit, error)
        response = fragment(request, "shop/_bag_drawer.html", context)
        response.status_code = 422 if error else 200
        return response
    return redirect("/bag", flash=flash)


@router.get("/fragments/bag")
async def bag_drawer(request: Request, visit: VisitDep) -> Response:
    visit.require()
    return fragment(request, "shop/_bag_drawer.html", await bag_context(visit))


@router.get("/bag")
async def bag(request: Request, visit: VisitDep) -> Response:
    visit.require()
    error = PICKUP_FAILURES.get(request.query_params.get("error", ""), "")
    context = await bag_context(visit, error)
    return html(request, "shop/bag.html", context)


@router.post("/bag/add")
async def add_to_bag(request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    variant = form.uuid("variant_id")
    product = form.uuid("product_id")
    if variant is None:
        if wants_fragment(request):
            return await bag_answer(request, visit, "", "Choose a size or colour first.")
        return redirect(f"/p/{product}?pick=1" if product else "/")
    quantity = max(1, min(10, form.number("quantity", 1)))
    groups = await visit.api.get("/me/cart")
    already = next(
        (
            line["quantity"]
            for group in groups
            for line in group["lines"]
            if line["variant_id"] == str(variant)
        ),
        0,
    )
    body = {"variant_id": str(variant), "quantity": min(10, already + quantity)}
    try:
        await visit.api.write("PUT", "/me/cart", body)
    except ApiFailure:
        if wants_fragment(request):
            return await bag_answer(request, visit, "", "That option cannot be added right now.")
        return redirect(f"/p/{product}?unavailable=1")
    return await bag_answer(request, visit, "added_to_cart")


@router.post("/bag/update")
async def update_bag(request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    picked = form.uuid("variant_id")
    if picked is None:
        return await bag_answer(request, visit, "saved")
    variant = str(picked)
    quantity = form.number("quantity", 1)
    if quantity <= 0:
        await visit.api.write("DELETE", f"/me/cart/{variant}")
        return await bag_answer(request, visit, "removed")
    try:
        body = {"variant_id": variant, "quantity": min(10, quantity)}
        await visit.api.write("PUT", "/me/cart", body)
    except ApiFailure:
        await visit.api.write("DELETE", f"/me/cart/{variant}")
        return await bag_answer(request, visit, "removed")
    return await bag_answer(request, visit, "saved")


@router.post("/bag/pickup")
async def pickup_from_bag(request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    store_id = form.get("store_id")
    groups = await visit.api.get("/me/cart")
    group = next((g for g in groups if g["store_id"] == store_id), None)
    lines = [
        {"variant_id": line["variant_id"], "quantity": line["quantity"]}
        for line in (group or {}).get("lines", [])
        if line["available"]
    ]
    if not lines:
        return redirect("/bag?error=invalid", htmx=wants_fragment(request))
    body = {"lines": lines[:20], "note": form.get("note")[:500] or None}
    try:
        created = await visit.api.write("POST", f"/stores/{store_id}/pickups", body)
    except ApiFailure as failure:
        code = failure.code if failure.code in PICKUP_FAILURES else "invalid"
        return redirect(f"/bag?error={code}", htmx=wants_fragment(request))
    for line in lines[:20]:
        await visit.api.write("DELETE", f"/me/cart/{line['variant_id']}")
    target = f"/account/pickups?placed={created['id']}"
    return redirect(target, flash="pickup_placed", htmx=wants_fragment(request))


@router.get("/fragments/quick/{product_id}")
async def quick_view(product_id: UUID, request: Request, visit: VisitDep) -> Response:
    product = await visit.api.maybe(f"/products/{product_id}")
    if product is None:
        response = fragment(request, "shop/_quick_missing.html", visit.page())
        response.status_code = 404
        return response
    images = await visit.api.maybe(f"/products/{product_id}/images") or []
    store = await visit.api.maybe(f"/stores/{product['store_id']}")
    member = False
    if visit.signed_in:
        member = product["store_id"] in await member_stores(visit)
    context = visit.page(product=product, images=images, store=store, member=member)
    return fragment(request, "shop/_quick.html", context)


async def store_cards(visit: Visit, store: dict[str, Any], q: str) -> list[dict[str, Any]]:
    params = {"q": q} if q else None
    found = await visit.api.maybe(f"/stores/{store['id']}/products", params) or []
    covers = await covers_of(visit, [item["id"] for item in found[:STORE_LIMIT]])
    return [
        {**item, "cover": covers.get(item["id"]), "store_name": store["name"]}
        for item in found[:STORE_LIMIT]
    ]


@router.get("/s/{slug}/products")
async def store_search(slug: str, request: Request, visit: VisitDep) -> Response:
    store = await visit.api.maybe(f"/store-by-slug/{slug}")
    if store is None:
        return Response(status_code=404)
    q = request.query_params.get("q", "").strip()[:80]
    items = await store_cards(visit, store, q if len(q) >= 2 else "")
    return fragment(request, "shop/_store_grid.html", visit.page(items=items, q=q, store=store))
