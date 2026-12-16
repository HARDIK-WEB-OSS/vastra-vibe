from datetime import UTC, datetime
from typing import Any

from fastapi import Request

from haatly.web.adapters.context import Visit

BATCH = 100
PER_PAGE = 5
REVIEWABLE_LIMIT = 20


async def rated(visit: Visit, stores: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(stores), BATCH):
        wanted = [("store_id", store["id"]) for store in stores[start : start + BATCH]]
        for item in await visit.api.maybe("/ratings", wanted) or []:
            found[item["store_id"]] = item
    return [{**store, "rating": found.get(store["id"])} for store in stores]


def picked_rating(request: Request) -> int | None:
    raw = request.query_params.get("rating", "")
    return int(raw) if raw in {"1", "2", "3", "4", "5"} else None


def may_read(visit: Visit, store: dict[str, Any], member: bool) -> bool:
    if store["rating"] is None or not store["rating"]["members_only"]:
        return True
    own = visit.store is not None and visit.store["id"] == store["id"]
    return member or own or visit.is_admin


async def entries(request: Request, visit: Visit, path: str, **params: Any) -> dict[str, Any]:
    wanted = {key: value for key, value in params.items() if value is not None}
    after = request.query_params.get("after")
    page = await visit.api.maybe(path, {**wanted, "after": after} if after else wanted)
    found: dict[str, Any] = page or {"items": [], "next": None}
    return found


async def review_section(
    request: Request, visit: Visit, store: dict[str, Any], member: bool
) -> dict[str, Any]:
    chosen = picked_rating(request)
    path = f"/stores/{store['id']}/review"
    standing = await visit.api.maybe(path) if visit.signed_in else None
    readable = may_read(visit, store, member)
    page = await entries(request, visit, f"{path}s", rating=chosen, limit=PER_PAGE)
    return {"reviews": page, "chosen": chosen, "standing": standing, "readable": readable}


def finished(item: dict[str, Any]) -> bool:
    if "starts_at" not in item:
        return bool(item["status"] == "collected")
    started = datetime.fromisoformat(item["starts_at"]) <= datetime.now(UTC)
    return started and item["status"] == "confirmed"


async def review_links(visit: Visit, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    links: dict[str, dict[str, Any]] = {}
    wanted = list(dict.fromkeys(item["store_id"] for item in items if finished(item)))
    for store_id in wanted[:REVIEWABLE_LIMIT]:
        store = await visit.api.maybe(f"/stores/{store_id}")
        standing = await visit.api.maybe(f"/stores/{store_id}/review")
        if store is not None and standing is not None and standing["can_write"]:
            links[store_id] = {"slug": store["slug"], "written": standing["mine"] is not None}
    return links
