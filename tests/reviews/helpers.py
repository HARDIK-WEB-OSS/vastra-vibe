from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text

from haatly.membership.public import MembershipLevel, MembershipStatus
from haatly.stores.public import PriceVisibility, Store, StoreStatus
from tests.world import Actor, Api, Seeder

PICKUP = """
INSERT INTO engagement.pickup_orders (id, store_id, user_id, status, total_paise, note,
    created_at, updated_at)
VALUES (gen_random_uuid(), :store, :person, :status, 100, '', now(), now())
"""
VISIT = """
INSERT INTO engagement.visits (id, store_id, user_id, starts_at, party_size, note, status,
    created_at, updated_at)
VALUES (gen_random_uuid(), :store, :person,
    now() + CAST(CAST(:offset AS text) AS interval), 2, '', :status, now(), now())
"""
DEAL = """
INSERT INTO trade.bulk_orders (id, buyer_store_id, seller_store_id, status, total_paise,
    created_at, updated_at)
VALUES (gen_random_uuid(), :buyer, :seller, :status, 100000, now(), now())
"""


@dataclass(frozen=True)
class Shop:
    owner: Actor
    store: Store

    @property
    def reviews(self) -> str:
        return f"/v1/stores/{self.store.id}/reviews"

    @property
    def review(self) -> str:
        return f"/v1/stores/{self.store.id}/review"


async def system(seeder: Seeder, sql: str, **values: Any) -> list[Any]:
    async with seeder.engine.begin() as connection:
        await connection.execute(text("SELECT set_config('app.role', 'system', true)"))
        result = await connection.execute(text(sql), values)
        return [tuple(row) for row in result] if result.returns_rows else []


async def open_shop(
    seeder: Seeder, prices: PriceVisibility = PriceVisibility.PUBLIC, *, published: bool = True
) -> Shop:
    owner = await seeder.user("owner")
    store = await seeder.store(owner, StoreStatus.ACTIVE, published=published, prices=prices)
    return Shop(owner, store)


async def member_of(seeder: Seeder, shop: Shop) -> Actor:
    person = await seeder.user("member")
    await seeder.membership(shop.store, person, MembershipLevel.CONNECTED, MembershipStatus.ACTIVE)
    return person


async def pickup(seeder: Seeder, shop: Shop, person: Actor, status: str = "collected") -> None:
    await system(seeder, PICKUP, store=shop.store.id, person=person.user_id, status=status)


async def visited(
    seeder: Seeder, shop: Shop, person: Actor, offset: str = "-1 day", status: str = "confirmed"
) -> None:
    values = {"store": shop.store.id, "person": person.user_id, "offset": offset}
    await system(seeder, VISIT, status=status, **values)


async def deal(seeder: Seeder, buyer: Shop, seller: Shop, status: str = "completed") -> None:
    await system(seeder, DEAL, buyer=buyer.store.id, seller=seller.store.id, status=status)


async def write(
    api: Api, shop: Shop, person: Actor, rating: int = 4, body: str = "Good cloth"
) -> httpx.Response:
    sent = {"rating": rating, "text": body}
    return await api.call("PUT", shop.review, token=person.token, json=sent)


async def customer_review(
    api: Api, seeder: Seeder, shop: Shop, rating: int = 4, body: str = "Good cloth"
) -> tuple[Actor, UUID]:
    person = await seeder.user("customer")
    await pickup(seeder, shop, person)
    response = await write(api, shop, person, rating, body)
    assert response.status_code == 200, response.text
    return person, UUID(response.json()["id"])


async def texts(api: Api, shop: Shop, person: Actor | None = None, query: str = "") -> list[str]:
    token = None if person is None else person.token
    response = await api.call("GET", f"{shop.reviews}{query}", token=token)
    assert response.status_code == 200, response.text
    return [item["text"] for item in response.json()["items"]]


async def rating(api: Api, shop: Shop, person: Actor | None = None) -> Any:
    token = None if person is None else person.token
    response = await api.call("GET", f"/v1/ratings?store_id={shop.store.id}", token=token)
    assert response.status_code == 200, response.text
    found = response.json()
    return found[0] if found else None
