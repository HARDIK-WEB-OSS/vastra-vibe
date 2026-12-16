from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response

from haatly.web.adapters.admin_routes import admin_page, forbidden
from haatly.web.adapters.context import Visit, VisitDep
from haatly.web.adapters.forms import Form, form_of
from haatly.web.adapters.internal import ApiFailure
from haatly.web.adapters.ratings import entries, picked_rating, rated
from haatly.web.adapters.render import html, redirect, safe_next
from haatly.web.adapters.seller_routes import guard, seller_page

router = APIRouter(include_in_schema=False)
PER_PAGE = 20
FAILURES = {
    "not_verified": "You can review this store after a completed pickup, visit or order there.",
    "review_hidden": "An administrator hid this review, so it cannot be changed.",
    "validation_error": "Choose 1 to 5 stars and write up to 1,000 characters.",
    "invalid": "Choose 1 to 5 stars and write up to 1,000 characters.",
    "rate_limited": "You have written a lot today. Try again tomorrow.",
    "not_found": "That review is no longer there.",
}
MODERATION = {"hide": "review_hidden", "restore": "review_restored", "dismiss": "review_kept"}


def failure_text(code: str) -> str:
    return FAILURES.get(code, "Something went wrong. Try again." if code else "")


def entry_of(form: Form) -> dict[str, Any]:
    return {"rating": form.number("rating"), "text": form.get("text").replace("\r\n", "\n")}


async def review_form(
    request: Request,
    visit: Visit,
    slug: str,
    error: str = "",
    entered: dict[str, Any] | None = None,
) -> Response:
    store = await visit.api.maybe(f"/store-by-slug/{slug}")
    if store is None:
        return html(request, "errors/404.html", visit.page(), status=404)
    [store] = await rated(visit, [store])
    standing = await visit.api.get(f"/stores/{store['id']}/review")
    values = entered or standing["mine"] or {"rating": 0, "text": ""}
    context = visit.page(store=store, standing=standing, values=values, error=error)
    return html(request, "shop/review_form.html", context, status=422 if entered else 200)


@router.get("/s/{slug}/review")
async def review_page(slug: str, request: Request, visit: VisitDep) -> Response:
    visit.require()
    error = failure_text(request.query_params.get("error", ""))
    return await review_form(request, visit, slug, error)


@router.post("/s/{slug}/review")
async def save_review(slug: str, request: Request, visit: VisitDep) -> Response:
    visit.require()
    entered = entry_of(await form_of(request))
    store = await visit.api.get(f"/store-by-slug/{slug}")
    try:
        await visit.api.write("PUT", f"/stores/{store['id']}/review", entered)
    except ApiFailure as failure:
        return await review_form(request, visit, slug, failure_text(failure.code), entered)
    return redirect(f"/s/{slug}#reviews", flash="review_saved")


@router.post("/s/{slug}/review/delete")
async def delete_review(slug: str, visit: VisitDep) -> Response:
    visit.require()
    store = await visit.api.get(f"/store-by-slug/{slug}")
    try:
        await visit.api.write("DELETE", f"/stores/{store['id']}/review")
    except ApiFailure as failure:
        return redirect(f"/s/{slug}/review?error={failure.code}")
    return redirect(f"/s/{slug}#reviews", flash="review_deleted")


@router.post("/reviews/{review_id}/report")
async def report(review_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    form = await form_of(request)
    back = safe_next(form.get("next"), "/")
    try:
        body = {"reason": form.get("reason")}
        await visit.api.write("POST", f"/reviews/{review_id}/report", body)
    except ApiFailure:
        return redirect(back, flash="review_not_reported")
    return redirect(back, flash="review_reported")


@router.get("/account/reviews")
async def my_reviews(request: Request, visit: VisitDep) -> Response:
    visit.require()
    page = await entries(request, visit, "/me/reviews", limit=PER_PAGE)
    return html(request, "account/reviews.html", visit.page(page=page))


@router.get("/seller/reviews")
async def received(request: Request, visit: VisitDep) -> Response:
    if (blocked := await guard(visit)) is not None:
        return blocked
    chosen = picked_rating(request)
    page = await entries(request, visit, "/seller/reviews", rating=chosen, limit=PER_PAGE)
    [own] = await rated(visit, [visit.store or {}])
    error = failure_text(request.query_params.get("error", ""))
    context = seller_page(
        visit, "/seller/reviews", page=page, chosen=chosen, rating=own["rating"], error=error
    )
    return html(request, "seller/reviews.html", context)


@router.post("/seller/reviews/{review_id}/reply")
async def reply(review_id: UUID, request: Request, visit: VisitDep) -> Response:
    visit.require()
    body = {"text": entry_of(await form_of(request))["text"]}
    try:
        await visit.api.write("PUT", f"/seller/reviews/{review_id}/reply", body)
    except ApiFailure as failure:
        return redirect(f"/seller/reviews?error={failure.code}")
    return redirect("/seller/reviews", flash="reply_saved")


@router.get("/admin/reviews")
async def flagged(request: Request, visit: VisitDep) -> Response:
    if (blocked := forbidden(request, visit)) is not None:
        return blocked
    hidden = request.query_params.get("show") == "hidden"
    page = await entries(
        request, visit, "/admin/reviews", hidden=str(hidden).lower(), limit=PER_PAGE
    )
    context = admin_page(visit, "/admin/reviews", page=page, hidden=hidden)
    return html(request, "admin/reviews.html", context)


@router.post("/admin/reviews/{review_id}/{action}")
async def moderate(review_id: UUID, action: str, request: Request, visit: VisitDep) -> Response:
    if (blocked := forbidden(request, visit)) is not None:
        return blocked
    back = "/admin/reviews?show=hidden" if action == "restore" else "/admin/reviews"
    if action not in MODERATION:
        return redirect(back)
    try:
        await visit.api.write("POST", f"/admin/reviews/{review_id}/{action}")
    except ApiFailure:
        return redirect(back)
    return redirect(back, flash=MODERATION[action])


async def trade_review(visit: Visit, method: str, store_id: UUID, body: Any = None) -> Response:
    visit.require()
    back = f"/seller/trade/stores/{store_id}"
    try:
        await visit.api.write(method, f"{back}/review", body)
    except ApiFailure as failure:
        return redirect(f"{back}?review_error={failure.code}#trade-reviews")
    flash = "review_deleted" if method == "DELETE" else "review_saved"
    return redirect(f"{back}#trade-reviews", flash=flash)


@router.post("/seller/trade/stores/{store_id}/review")
async def save_trade_review(store_id: UUID, request: Request, visit: VisitDep) -> Response:
    return await trade_review(visit, "PUT", store_id, entry_of(await form_of(request)))


@router.post("/seller/trade/stores/{store_id}/review/delete")
async def delete_trade_review(store_id: UUID, visit: VisitDep) -> Response:
    return await trade_review(visit, "DELETE", store_id)
