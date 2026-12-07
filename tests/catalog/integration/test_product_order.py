import pytest

from haatly.stores.public import StoreStatus
from tests.world import Api, Seeder

pytestmark = pytest.mark.anyio


async def test_a_seller_arranges_products_and_the_store_page_follows(
    api: Api, seeder: Seeder
) -> None:
    owner = await seeder.user("owner")
    store = await seeder.store(owner, StoreStatus.ACTIVE, published=True)
    first, second, third = [await seeder.product(store) for _ in range(3)]
    wanted = [str(third.id), str(first.id)]
    arranged = await api.call(
        "PUT", "/v1/seller/products/order", token=owner.token, json={"product_ids": wanted}
    )
    assert arranged.status_code == 200
    assert [p["id"] for p in arranged.json()] == [*wanted, str(second.id)]
    mine = await api.call("GET", "/v1/seller/products", token=owner.token)
    assert [p["id"] for p in mine.json()] == [*wanted, str(second.id)]
    shown = await api.call("GET", f"/v1/stores/{store.id}/products")
    assert [p["id"] for p in shown.json()] == [*wanted, str(second.id)]


async def test_a_seller_cannot_arrange_another_stores_products(api: Api, seeder: Seeder) -> None:
    owner = await seeder.user("owner")
    store = await seeder.store(owner, StoreStatus.ACTIVE, published=True)
    other = await seeder.user("other")
    await seeder.store(other, StoreStatus.ACTIVE, published=True)
    product = await seeder.product(store)
    refused = await api.call(
        "PUT",
        "/v1/seller/products/order",
        token=other.token,
        json={"product_ids": [str(product.id)]},
    )
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_order")


async def test_an_order_lists_each_product_once(api: Api, seeder: Seeder) -> None:
    owner = await seeder.user("owner")
    store = await seeder.store(owner, StoreStatus.ACTIVE, published=True)
    product = await seeder.product(store)
    twice = [str(product.id), str(product.id)]
    refused = await api.call(
        "PUT", "/v1/seller/products/order", token=owner.token, json={"product_ids": twice}
    )
    assert refused.status_code == 422


async def test_a_buyer_cannot_arrange_products(api: Api, seeder: Seeder) -> None:
    owner = await seeder.user("owner")
    store = await seeder.store(owner, StoreStatus.ACTIVE, published=True)
    product = await seeder.product(store)
    buyer = await seeder.user("buyer")
    refused = await api.call(
        "PUT",
        "/v1/seller/products/order",
        token=buyer.token,
        json={"product_ids": [str(product.id)]},
    )
    assert refused.status_code in (403, 404)
