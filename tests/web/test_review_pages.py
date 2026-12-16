from typing import Any
from urllib.parse import urlencode

import httpx
import pytest

from haatly.stores.public import PriceVisibility
from tests.reviews.helpers import (
    customer_review,
    deal,
    member_of,
    open_shop,
    pickup,
    texts,
    visited,
)
from tests.web.test_pages import stock
from tests.world import ANONYMOUS, Actor, Api, Seeder

pytestmark = pytest.mark.anyio


async def see(api: Api, path: str, actor: Actor = ANONYMOUS) -> str:
    response = await api.call("GET", path, token=actor.token)
    assert response.status_code == 200, (path, response.status_code)
    return response.text


async def submit(api: Api, path: str, actor: Actor, **fields: Any) -> httpx.Response:
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    body = urlencode(fields).encode()
    return await api.call("POST", path, token=actor.token, headers=form, content=body)


async def test_a_customer_writes_edits_and_deletes_from_the_pages(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    person = await member_of(seeder, shop)
    form = f"/s/{shop.store.slug}/review"
    assert "after a completed pickup" in await see(api, form, person)
    await pickup(seeder, shop, person)
    await visited(seeder, shop, person)
    for path in ("/account/pickups", "/account/visits"):
        assert "Review this store" in await see(api, path, person)
    assert "Write a review" in await see(api, f"/s/{shop.store.slug}", person)
    bad = await submit(api, form, person, rating="", text="Kept while I fix it")
    assert bad.status_code == 422
    assert "Kept while I fix it" in bad.text
    saved = await submit(api, form, person, rating="4", text="Line one\r\nLine two")
    assert saved.headers["location"] == f"/s/{shop.store.slug}#reviews"
    assert await texts(api, shop) == ["Line one\nLine two"]
    page = await see(api, f"/s/{shop.store.slug}", person)
    assert "Verified: picked up" in page
    assert "Edit your review" in page
    assert "Edit your review" in await see(api, "/account/pickups", person)
    assert "Line one" in await see(api, "/account/reviews", person)
    assert (await submit(api, f"{form}/delete", person)).status_code == 303
    assert "No reviews yet" in await see(api, "/account/reviews", person)
    failed = await submit(api, f"{form}/delete", person)
    assert "error=not_found" in failed.headers["location"]


async def test_cards_and_store_page_show_average_count_filter_and_pages(
    api: Api, seeder: Seeder
) -> None:
    shop = await open_shop(seeder)
    for n in range(6):
        await customer_review(api, seeder, shop, 5 if n else 2, f"Entry {n}")
    cards = await see(api, f"/stores?q={shop.store.name.replace(' ', '+')}")
    assert "4.5" in cards
    page = await see(api, f"/s/{shop.store.slug}")
    assert "4.5 of 5 · 6" in page
    assert "Entry 5" in page
    assert "Entry 0" not in page
    assert "Older entries" in page
    low = await see(api, f"/s/{shop.store.slug}?rating=2")
    assert "Entry 0" in low
    assert "Entry 5" not in low
    listed = (await api.call("GET", f"{shop.reviews}?limit=5")).json()
    older = await see(api, f"/s/{shop.store.slug}?after={listed['next']}")
    assert "Entry 0" in older
    assert "Newest entries" in older


async def test_the_seller_replies_and_the_admin_hides(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder, PriceVisibility.MEMBERS)
    author, review_id = await customer_review(api, seeder, shop, 1, "Cost me Rs 999")
    assert "Cost me Rs 999" in await see(api, "/seller/reviews", shop.owner)
    reply = f"/seller/reviews/{review_id}/reply"
    assert (await submit(api, reply, shop.owner, text="Sorry")).status_code == 303
    assert "error=" in (await submit(api, reply, shop.owner, text=" ")).headers["location"]
    member = await member_of(seeder, shop)
    shown = await see(api, f"/s/{shop.store.slug}", member)
    assert "Cost me Rs 999" in shown
    assert "Sorry" in shown
    assert "Rs 999" not in await see(api, f"/s/{shop.store.slug}")
    report = f"/reviews/{review_id}/report"
    sent = await submit(api, report, member, reason="Untrue", next=f"/s/{shop.store.slug}")
    assert sent.headers["location"] == f"/s/{shop.store.slug}"
    assert (
        (await submit(api, report, ANONYMOUS, reason="x")).headers["location"].startswith("/login")
    )
    admin = await seeder.user("admin", admin=True)
    flagged = await see(api, "/admin/reviews", admin)
    assert "Untrue" in flagged
    assert "Reviews" in await see(api, "/admin", admin)
    for action in ("hide", "unknown"):
        path = f"/admin/reviews/{review_id}/{action}"
        assert (await submit(api, path, admin)).status_code == 303
    assert "Cost me Rs 999" not in await see(api, f"/s/{shop.store.slug}", member)
    assert "administrator hid" in await see(api, "/account/reviews", author)
    assert "administrator hid" in await see(api, f"/s/{shop.store.slug}/review", author)
    assert "administrator hid" in await see(api, "/seller/reviews", shop.owner)
    assert "Cost me Rs 999" in await see(api, "/admin/reviews?show=hidden", admin)
    await submit(api, f"/admin/reviews/{review_id}/restore", admin)
    assert "Cost me Rs 999" in await see(api, f"/s/{shop.store.slug}", member)


async def test_trade_partners_review_on_the_business_page(api: Api, seeder: Seeder) -> None:
    buyer, seller = await open_shop(seeder, published=False), await open_shop(seeder)
    page = f"/seller/trade/stores/{seller.store.id}"
    assert "after a maal parchi is completed" in await see(api, page, buyer.owner)
    refused = await submit(api, f"{page}/review", buyer.owner, rating="5", text="Early")
    assert "review_error=not_verified" in refused.headers["location"]
    await deal(seeder, buyer, seller)
    back = f"/seller/trade/stores/{buyer.store.id}"
    assert f'{back}#trade-reviews"' in await see(api, "/seller/trade/orders", seller.owner)
    for path, actor in ((page, buyer.owner), (back, seller.owner)):
        assert (await submit(api, f"{path}/review", actor, rating="5", text="Fair")).is_redirect
        shown = await see(api, path, actor)
        assert "Verified: maal order" in shown
        assert "Edit your trade review" in shown
    assert buyer.store.name in await see(api, page, seller.owner)
    await submit(api, f"{page}/review/delete", buyer.owner)
    assert "No trade reviews yet" in await see(api, page, seller.owner)


async def test_a_pickup_order_needs_no_note(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    person = await member_of(seeder, shop)
    product = await seeder.product(shop.store, title="Plain dupatta", category="dupattas")
    variant = await seeder.variant(product, 50_000)
    await stock(api, shop.owner, variant.id)
    await submit(api, "/bag/add", person, product_id=product.id, variant_id=variant.id, quantity=1)
    placed = await submit(api, "/bag/pickup", person, store_id=shop.store.id, note="")
    assert placed.headers["location"].startswith("/account/pickups?placed=")
