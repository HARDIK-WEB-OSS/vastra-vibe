from typing import Any

import httpx
import pytest

from tests.reviews.helpers import Shop, customer_review, deal, open_shop
from tests.world import ANONYMOUS, Actor, Api, Seeder

pytestmark = pytest.mark.anyio


def path(shop: Shop, tail: str = "review") -> str:
    return f"/v1/seller/trade/stores/{shop.store.id}/{tail}"


async def rate(api: Api, actor: Actor, about: Shop, stars: int, body: str) -> httpx.Response:
    sent = {"rating": stars, "text": body}
    return await api.call("PUT", path(about), token=actor.token, json=sent)


async def book(api: Api, actor: Actor, about: Shop) -> Any:
    response = await api.call("GET", path(about, "reviews"), token=actor.token)
    assert response.status_code == 200, response.text
    return response.json()


async def test_both_sides_review_after_a_completed_maal_parchi(api: Api, seeder: Seeder) -> None:
    buyer, seller = await open_shop(seeder), await open_shop(seeder)
    await deal(seeder, buyer, seller, "dispatched")
    refused = await rate(api, buyer.owner, seller, 5, "Too early")
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "not_verified")
    await deal(seeder, buyer, seller)
    assert (await rate(api, buyer.owner, seller, 5, "Even weave")).status_code == 204
    assert (await rate(api, seller.owner, buyer, 4, "Paid on time")).status_code == 204
    found = await book(api, seller.owner, seller)
    assert (found["average"], found["count"]) == (5.0, 1)
    assert (found["items"][0]["author"], found["items"][0]["mine"]) == (buyer.store.name, False)
    assert (await book(api, buyer.owner, seller))["mine"]["text"] == "Even weave"
    alerts = await api.call("GET", "/v1/me/notifications", token=seller.owner.token)
    titles = [alert["title"] for alert in alerts.json()]
    assert f"{buyer.store.name} reviewed you as a trade partner" in titles


async def test_a_trade_review_can_be_changed_and_removed(api: Api, seeder: Seeder) -> None:
    buyer, seller = await open_shop(seeder), await open_shop(seeder)
    await deal(seeder, buyer, seller)
    for body in ("Good", "Better"):
        await rate(api, buyer.owner, seller, 3, body)
    found = await book(api, buyer.owner, seller)
    assert [(item["text"], item["edited"]) for item in found["items"]] == [("Better", True)]
    assert (await api.call("DELETE", path(seller), token=seller.owner.token)).status_code == 404
    assert (await api.call("DELETE", path(seller), token=buyer.owner.token)).status_code == 204
    assert (await book(api, buyer.owner, seller))["items"] == []


async def test_trade_reviews_are_for_sellers_only(api: Api, seeder: Seeder) -> None:
    buyer, seller = await open_shop(seeder), await open_shop(seeder)
    await deal(seeder, buyer, seller)
    await rate(api, buyer.owner, seller, 5, "Wholesale secret")
    await customer_review(api, seeder, seller)
    bystander = await open_shop(seeder)
    assert (await book(api, bystander.owner, seller))["items"][0]["text"] == "Wholesale secret"
    page = f"/seller/trade/stores/{seller.store.id}"
    shown = await api.call("GET", page, token=bystander.owner.token)
    assert "Wholesale secret" in shown.text
    assert "Verified: maal order" in shown.text
    consumer = await seeder.user("consumer")
    for person in (ANONYMOUS, consumer):
        for target in (path(seller, "reviews"), page, seller.reviews, f"/s/{seller.store.slug}"):
            response = await api.call("GET", target, token=person.token)
            assert "Wholesale secret" not in response.text


async def test_an_unpublished_author_is_named_only_to_the_store_it_reviewed(
    api: Api, seeder: Seeder
) -> None:
    author, seller = await open_shop(seeder, published=False), await open_shop(seeder)
    bystander = await open_shop(seeder)
    await deal(seeder, author, seller)
    assert (await rate(api, author.owner, seller, 2, "Slow")).status_code == 204
    assert (await book(api, seller.owner, seller))["items"][0]["author"] == author.store.name
    assert (await book(api, bystander.owner, seller))["items"][0]["author"] == "A store"
    hidden = await api.call("GET", path(author, "reviews"), token=bystander.owner.token)
    assert hidden.status_code == 404
