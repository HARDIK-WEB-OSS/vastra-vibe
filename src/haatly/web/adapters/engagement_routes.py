from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response

from haatly.web.adapters.context import Visit, VisitDep
from haatly.web.adapters.forms import form_of, paise_of
from haatly.web.adapters.internal import ApiFailure
from haatly.web.adapters.ratings import review_links
from haatly.web.adapters.render import INDIA, html, redirect
from haatly.web.adapters.seller_routes import guard, seller_page

router = APIRouter(include_in_schema=False)
IST = "+05:30"
TIME_SLOTS = tuple(f"{hour:02d}:{minute:02d}" for hour in range(9, 21) for minute in (0, 30))
REPLY_KINDS = (
    ("quote", "We have it: here is the price"),
    ("alternative", "We have something similar"),
    ("visit", "Come and see it at the store"),
    ("unavailable", "Sorry, we cannot get it"),
    ("message", "Just a message"),
)
FAILURES = {
    "members_only": "Only members of this store can do that. Ask to join first.",
    "wrong_state": "That cannot be done any more. The page shows the latest status.",
    "invalid": "Check the details and try again.",
    "validation_error": "Check the details and try again.",
}


async def member_store(visit: Visit, slug: str) -> tuple[dict[str, Any] | None, bool]:
    store = await visit.api.maybe(f"/store-by-slug/{slug}")
    if store is None or not visit.signed_in:
        return store, False
    mine = await visit.api.every_or_none("/me/memberships")
    active = any(m["store_id"] == store["id"] and m["status"] == "active" for m in mine)
    return store, active


def error_of(request: Request) -> str:
    code = request.query_params.get("error", "")
    return FAILURES.get(code, "Something went wrong. Try again." if code else "")


async def form_page(request: Request, visit: Visit, slug: str, template: str) -> Response:
    visit.require()
    store, member = await member_store(visit, slug)
    if store is None:
        return html(request, "errors/404.html", visit.page(), status=404)
    today = datetime.now(INDIA).date()
    context = visit.page(
        store=store,
        member=member,
        error=error_of(request),
        slots=TIME_SLOTS,
        today=today.isoformat(),
        last_day=(today + timedelta(days=59)).isoformat(),
    )
    return html(request, template, context)


@router.get("/s/{slug}/request")
async def request_page(slug: str, request: Request, visit: VisitDep) -> Response:
    return await form_page(request, visit, slug, "shop/request_form.html")


@router.post("/s/{slug}/request")
async def send_request(slug: str, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    store = await visit.api.get(f"/store-by-slug/{slug}")
    body = {
        "what": form.get("what"),
        "details": form.get("details"),
        "size": form.get("size"),
        "colour": form.get("colour"),
        "quantity": max(1, min(1000, form.number("quantity", 1))),
        "budget_paise": paise_of(form.get("budget")),
    }
    try:
        await visit.api.write("POST", f"/stores/{store['id']}/requests", body)
    except ApiFailure as failure:
        return redirect(f"/s/{slug}/request?error={failure.code}")
    return redirect("/account/requests", flash="request_sent")


@router.get("/s/{slug}/visit")
async def visit_page(slug: str, request: Request, visit: VisitDep) -> Response:
    return await form_page(request, visit, slug, "shop/visit_form.html")


def moment_of(day: str, slot: str) -> str | None:
    try:
        return datetime.fromisoformat(f"{day}T{slot}:00{IST}").isoformat()
    except ValueError:
        return None


@router.post("/s/{slug}/visit")
async def book_visit(slug: str, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    store = await visit.api.get(f"/store-by-slug/{slug}")
    starts_at = moment_of(form.get("day"), form.get("slot"))
    if starts_at is None:
        return redirect(f"/s/{slug}/visit?error=invalid")
    body = {
        "starts_at": starts_at,
        "party_size": max(1, min(20, form.number("party_size", 1))),
        "note": form.get("note"),
    }
    try:
        await visit.api.write("POST", f"/stores/{store['id']}/visits", body)
    except ApiFailure as failure:
        return redirect(f"/s/{slug}/visit?error={failure.code}")
    return redirect("/account/visits", flash="visit_requested")


@router.post("/p/{product_id}/pickup")
async def order_pickup(product_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    product = await visit.api.get(f"/products/{product_id}")
    variant_id = form.uuid("variant_id")
    if variant_id is None:
        return redirect(f"/p/{product_id}?pick=1")
    body = {
        "lines": [{"variant_id": str(variant_id), "quantity": max(1, form.number("quantity", 1))}],
        "note": form.get("note"),
    }
    try:
        created = await visit.api.write("POST", f"/stores/{product['store_id']}/pickups", body)
    except ApiFailure as failure:
        return redirect(f"/p/{product_id}?pickup_error={failure.code}")
    return redirect(f"/account/pickups?placed={created['id']}", flash="pickup_placed")


async def account_list(request: Request, visit: Visit, path: str, template: str) -> Response:
    visit.require()
    items = await visit.api.get(path)
    links = {} if path == "/me/requests" else await review_links(visit, items)
    context = visit.page(items=items, error=error_of(request), review_links=links)
    return html(request, template, context)


@router.get("/account/requests")
async def my_requests(request: Request, visit: VisitDep) -> Response:
    return await account_list(request, visit, "/me/requests", "account/requests.html")


@router.get("/account/visits")
async def my_visits(request: Request, visit: VisitDep) -> Response:
    return await account_list(request, visit, "/me/visits", "account/visits.html")


@router.get("/account/pickups")
async def my_pickups(request: Request, visit: VisitDep) -> Response:
    return await account_list(request, visit, "/me/pickups", "account/pickups.html")


async def act(visit: Visit, api_path: str, back: str, body: Any = None) -> Response:
    visit.require()
    try:
        await visit.api.write("POST", api_path, body)
    except ApiFailure as failure:
        return redirect(f"{back}?error={failure.code}")
    return redirect(back, flash="done")


@router.post("/account/requests/{request_id}/withdraw")
async def withdraw(request_id: UUID, visit: VisitDep) -> Response:
    return await act(visit, f"/me/requests/{request_id}/withdraw", "/account/requests")


@router.post("/account/visits/{visit_id}/cancel")
async def cancel_visit(visit_id: UUID, visit: VisitDep) -> Response:
    return await act(visit, f"/me/visits/{visit_id}/cancel", "/account/visits")


@router.post("/account/visits/{visit_id}/accept")
async def accept_time(visit_id: UUID, visit: VisitDep) -> Response:
    return await act(visit, f"/me/visits/{visit_id}/accept", "/account/visits")


@router.post("/account/pickups/{pickup_id}/cancel")
async def cancel_pickup(pickup_id: UUID, visit: VisitDep) -> Response:
    return await act(visit, f"/me/pickups/{pickup_id}/cancel", "/account/pickups")


@router.get("/notifications")
async def notifications(request: Request, visit: VisitDep) -> Response:
    visit.require()
    items = await visit.api.get("/me/notifications")
    response = html(request, "account/notifications.html", visit.page(items=items))
    if any(item["unread"] for item in items):
        await visit.api.write("POST", "/me/notifications/read")
    return response


async def seller_list(request: Request, visit: Visit, path: str, template: str) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    items = await visit.api.get(path)
    context = seller_page(
        visit,
        path,
        items=items,
        error=error_of(request),
        reply_kinds=REPLY_KINDS,
        slots=TIME_SLOTS,
    )
    return html(request, template, context)


@router.get("/seller/requests")
async def store_requests(request: Request, visit: VisitDep) -> Response:
    return await seller_list(request, visit, "/seller/requests", "seller/requests.html")


@router.post("/seller/requests/{request_id}/answer")
async def answer(request_id: UUID, request: Request, visit: VisitDep) -> Response:
    form = await form_of(request)
    body = {
        "kind": form.get("kind") or "message",
        "text": form.get("text"),
        "quote_paise": paise_of(form.get("quote")),
    }
    return await act(visit, f"/seller/requests/{request_id}/answer", "/seller/requests", body)


@router.post("/seller/requests/{request_id}/close")
async def close(request_id: UUID, visit: VisitDep) -> Response:
    return await act(visit, f"/seller/requests/{request_id}/close", "/seller/requests")


@router.get("/seller/visits")
async def store_visits(request: Request, visit: VisitDep) -> Response:
    return await seller_list(request, visit, "/seller/visits", "seller/visits.html")


async def answer_visit(visit_id: UUID, request: Request, visit: Visit, outcome: str) -> Response:
    form = await form_of(request)
    body: dict[str, Any] = {"reply": form.get("reply")}
    if outcome == "suggest":
        starts_at = moment_of(form.get("day"), form.get("slot"))
        if starts_at is None:
            return redirect("/seller/visits?error=invalid")
        body["starts_at"] = starts_at
    return await act(visit, f"/seller/visits/{visit_id}/{outcome}", "/seller/visits", body)


@router.post("/seller/visits/{visit_id}/confirm")
async def confirm_visit(visit_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await answer_visit(visit_id, request, visit, "confirm")


@router.post("/seller/visits/{visit_id}/decline")
async def decline_visit(visit_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await answer_visit(visit_id, request, visit, "decline")


@router.post("/seller/visits/{visit_id}/suggest")
async def suggest_visit(visit_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await answer_visit(visit_id, request, visit, "suggest")


@router.get("/seller/pickups")
async def store_pickups(request: Request, visit: VisitDep) -> Response:
    return await seller_list(request, visit, "/seller/pickups", "seller/pickups.html")


async def move_pickup(pickup_id: UUID, request: Request, visit: Visit, step: str) -> Response:
    form = await form_of(request)
    body = {"reply": form.get("reply")}
    return await act(visit, f"/seller/pickups/{pickup_id}/{step}", "/seller/pickups", body)


@router.post("/seller/pickups/{pickup_id}/accept")
async def accept_pickup(pickup_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await move_pickup(pickup_id, request, visit, "accept")


@router.post("/seller/pickups/{pickup_id}/ready")
async def ready_pickup(pickup_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await move_pickup(pickup_id, request, visit, "ready")


@router.post("/seller/pickups/{pickup_id}/collected")
async def collected_pickup(pickup_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await move_pickup(pickup_id, request, visit, "collected")


@router.post("/seller/pickups/{pickup_id}/cancel")
async def store_cancel_pickup(pickup_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await move_pickup(pickup_id, request, visit, "cancel")
