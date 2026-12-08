from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from haatly.catalog.public import ProductVisibility
from haatly.membership.public import (
    MembershipLevel,
    MembershipStatus,
    SqlMembershipUnitOfWorkFactory,
)
from haatly.platform.public import SYSTEM
from haatly.stores.public import Store, StoreStatus
from tests.world import Actor, Api, Seeder

pytestmark = pytest.mark.anyio


async def shop(seeder: Seeder) -> tuple[Actor, Store, str]:
    owner = await seeder.user("owner")
    store = await seeder.store(owner, StoreStatus.ACTIVE, published=True)
    product = await seeder.product(store, visibility=ProductVisibility.MEMBERS)
    await seeder.variant(product, 123_400)
    return owner, store, str(product.id)


async def end_now(seeder: Seeder, engine: AsyncEngine, membership_id: str) -> None:
    now = seeder.clock.now()
    async with SqlMembershipUnitOfWorkFactory(engine)(SYSTEM) as uow:
        ended = await uow.memberships.set_term(UUID(membership_id), now - timedelta(minutes=1), now)
    assert ended is not None


async def test_the_seller_removes_a_member_who_loses_access_and_can_ask_again(
    api: Api, seeder: Seeder
) -> None:
    owner, store, product_id = await shop(seeder)
    buyer = await seeder.user("buyer")
    member = await seeder.membership(
        store, buyer, MembershipLevel.CONNECTED, MembershipStatus.ACTIVE
    )
    assert (await api.call("GET", f"/v1/products/{product_id}", token=buyer.token)).is_success
    path = f"/v1/seller/members/{member.id}"
    assert (await api.call("DELETE", path, token=owner.token)).status_code == 204
    assert (await api.call("DELETE", path, token=owner.token)).status_code == 404
    hidden = await api.call("GET", f"/v1/products/{product_id}", token=buyer.token)
    assert hidden.status_code == 404
    again = await api.call("POST", f"/v1/stores/{store.id}/join", token=buyer.token)
    assert (again.status_code, again.json()["status"]) == (201, "pending")


async def test_unblocking_removes_the_block_without_making_a_member(
    api: Api, seeder: Seeder
) -> None:
    owner, store, _ = await shop(seeder)
    buyer = await seeder.user("buyer")
    blocked = await seeder.membership(
        store, buyer, MembershipLevel.CONNECTED, MembershipStatus.BLOCKED
    )
    path = f"/v1/seller/members/{blocked.id}"
    assert (await api.call("DELETE", path, token=owner.token)).status_code == 204
    again = await api.call("POST", f"/v1/stores/{store.id}/join", token=buyer.token)
    assert again.json()["status"] == "pending"


async def test_only_the_store_can_remove_its_members(api: Api, seeder: Seeder) -> None:
    _, store, _ = await shop(seeder)
    buyer = await seeder.user("buyer")
    member = await seeder.membership(
        store, buyer, MembershipLevel.CONNECTED, MembershipStatus.ACTIVE
    )
    other_owner = await seeder.user("other")
    await seeder.store(other_owner, StoreStatus.ACTIVE, published=True)
    path = f"/v1/seller/members/{member.id}"
    assert (await api.call("DELETE", path, token=other_owner.token)).status_code == 404
    assert (await api.call("DELETE", path, token=buyer.token)).status_code in (403, 404)
    mine = await api.call("GET", "/v1/me/memberships", token=buyer.token)
    assert [m["status"] for m in mine.json()["items"]] == ["active"]


async def test_approving_with_a_length_ends_the_membership_and_access(
    api: Api, seeder: Seeder, app_engine: AsyncEngine
) -> None:
    owner, store, product_id = await shop(seeder)
    buyer = await seeder.user("buyer")
    joined = await api.call("POST", f"/v1/stores/{store.id}/join", token=buyer.token)
    membership_id = joined.json()["id"]
    approved = await api.call(
        "POST",
        f"/v1/seller/members/{membership_id}/approve",
        token=owner.token,
        json={"member_days": 30},
    )
    assert approved.json()["status"] == "active"
    assert approved.json()["ends_at"] is not None
    assert (await api.call("GET", f"/v1/products/{product_id}", token=buyer.token)).is_success
    await end_now(seeder, app_engine, membership_id)
    mine = await api.call("GET", "/v1/me/memberships", token=buyer.token)
    assert [m["status"] for m in mine.json()["items"]] == ["expired"]
    gone = await api.call("GET", f"/v1/products/{product_id}", token=buyer.token)
    assert gone.status_code == 404
    asked = await api.call(
        "POST", f"/v1/stores/{store.id}/requests", token=buyer.token, json={"what": "kurta"}
    )
    assert asked.status_code in (403, 404)
    again = await api.call("POST", f"/v1/stores/{store.id}/join", token=buyer.token)
    assert (again.status_code, again.json()["status"]) == (201, "pending")


async def test_the_seller_renews_or_clears_a_length(
    api: Api, seeder: Seeder, app_engine: AsyncEngine
) -> None:
    owner, store, product_id = await shop(seeder)
    buyer = await seeder.user("buyer")
    member = await seeder.membership(
        store, buyer, MembershipLevel.CONNECTED, MembershipStatus.ACTIVE
    )
    await end_now(seeder, app_engine, str(member.id))
    path = f"/v1/seller/members/{member.id}/term"
    renewed = await api.call("PUT", path, token=owner.token, json={"member_days": 7})
    assert renewed.json()["status"] == "active"
    assert (await api.call("GET", f"/v1/products/{product_id}", token=buyer.token)).is_success
    cleared = await api.call("PUT", path, token=owner.token, json={"member_days": None})
    assert cleared.json()["ends_at"] is None
    too_long = await api.call("PUT", path, token=owner.token, json={"member_days": 4000})
    assert too_long.status_code == 422


async def test_an_invitation_with_a_length_gives_a_membership_that_ends(
    api: Api, seeder: Seeder
) -> None:
    owner, _, _ = await shop(seeder)
    buyer = await seeder.user("buyer")
    issued = await api.call(
        "POST",
        "/v1/seller/invitations",
        token=owner.token,
        json={"label": "trial", "member_days": 10},
    )
    assert issued.json()["member_days"] == 10
    accepted = await api.call(
        "POST", "/v1/invitations/accept", token=buyer.token, json={"token": issued.json()["token"]}
    )
    assert accepted.status_code == 200
    ends = accepted.json()["ends_at"]
    assert ends is not None
    plain = await api.call(
        "POST", "/v1/seller/invitations", token=owner.token, json={"label": "forever"}
    )
    other = await seeder.user("other")
    forever = await api.call(
        "POST", "/v1/invitations/accept", token=other.token, json={"token": plain.json()["token"]}
    )
    assert forever.json()["ends_at"] is None
