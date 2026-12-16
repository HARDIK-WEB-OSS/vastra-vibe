from typing import Any

import pytest
from sqlalchemy import text

from haatly.stores.public import Store, StoreStatus
from tests.world import Actor, Api, Seeder

pytestmark = pytest.mark.anyio
PLACE = """
INSERT INTO trade.bulk_orders (id, buyer_store_id, seller_store_id, status, total_paise,
    created_at, updated_at)
VALUES (gen_random_uuid(), :buyer, :seller, :status, 100000, now(), now())
"""
CONNECT = """
INSERT INTO trade.connections (id, from_store_id, to_store_id, status, created_at, updated_at)
VALUES (gen_random_uuid(), :buyer, :seller, 'accepted', now(), now())
"""
ASK = """
INSERT INTO trade.enquiries (id, from_store_id, to_store_id, subject, created_at, updated_at)
VALUES (gen_random_uuid(), :buyer, :seller, 'Rates', now(), now())
"""


async def run(seeder: Seeder, sql: str, **values: Any) -> None:
    async with seeder.engine.begin() as connection:
        await connection.execute(text("SELECT set_config('app.role', 'system', true)"))
        await connection.execute(text(sql), values)


async def shop(
    seeder: Seeder, name: str, published: bool, status: StoreStatus = StoreStatus.ACTIVE
) -> tuple[Actor, Store]:
    owner = await seeder.user(name)
    return owner, await seeder.store(owner, status, published=published)


async def get(api: Api, path: str, actor: Actor) -> Any:
    response = await api.call("GET", path, token=actor.token)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("status", [StoreStatus.ACTIVE, StoreStatus.SUSPENDED])
async def test_the_receiving_seller_sees_the_name_of_an_unpublished_sender(
    api: Api, seeder: Seeder, status: StoreStatus
) -> None:
    _, sender = await shop(seeder, "sender", False, status)
    receiver, received = await shop(seeder, "receiver", True)
    for sql in (CONNECT, ASK):
        await run(seeder, sql, buyer=sender.id, seller=received.id)
    await run(seeder, PLACE, buyer=sender.id, seller=received.id, status="requested")
    for path in ("orders", "connections", "enquiries"):
        [item] = await get(api, f"/v1/seller/trade/{path}", receiver)
        assert item["other_name"] == sender.name
    page = await api.call("GET", "/seller/trade/orders", token=receiver.token)
    link = f'href="/seller/trade/stores/{sender.id}"'
    assert sender.name in page.text
    assert link in page.text
    business = await api.call("GET", f"/seller/trade/stores/{sender.id}", token=receiver.token)
    assert business.status_code == 200
    assert sender.name in business.text
    assert "not published" in business.text


async def test_a_partner_profile_is_limited_and_only_for_trade_partners(
    api: Api, seeder: Seeder
) -> None:
    _, sender = await shop(seeder, "sender", False)
    receiver, received = await shop(seeder, "receiver", True)
    stranger, _ = await shop(seeder, "stranger", True)
    path = f"/seller/trade/stores/{sender.id}"
    assert (await api.call("GET", f"/v1{path}", token=receiver.token)).status_code == 404
    await run(seeder, PLACE, buyer=sender.id, seller=received.id, status="requested")
    profile = await get(api, f"/v1{path}", receiver)
    assert (profile["name"], profile["is_live"]) == (sender.name, False)
    assert sender.description not in str(profile)
    for prefix in ("", "/v1"):
        hidden = await api.call("GET", f"{prefix}{path}", token=stranger.token)
        assert hidden.status_code == 404
        assert sender.name not in hidden.text


async def test_the_owner_opens_their_own_business_page(api: Api, seeder: Seeder) -> None:
    owner, store = await shop(seeder, "owner", False)
    page = await api.call("GET", f"/seller/trade/stores/{store.id}", token=owner.token)
    assert page.status_code == 200
    assert store.name in page.text
    assert "Send connection request" not in page.text
