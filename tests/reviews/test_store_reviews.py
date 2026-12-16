from collections.abc import Mapping

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from haatly.catalog.public import ProductVisibility
from haatly.stores.public import PriceVisibility
from tests.reviews.helpers import (
    customer_review,
    member_of,
    open_shop,
    pickup,
    rating,
    system,
    texts,
    visited,
    write,
)
from tests.world import ANONYMOUS, Api, Seeder

pytestmark = pytest.mark.anyio
ANSWER = "UPDATE reviews.store_reviews SET reply = 'x', replied_at = now() WHERE id = :id"


async def test_a_review_needs_a_completed_pickup_visit_or_order(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    person = await seeder.user("buyer")
    assert (await write(api, shop, ANONYMOUS)).status_code == 401
    await pickup(seeder, shop, person, "ready")
    await visited(seeder, shop, person, "1 day")
    await visited(seeder, shop, person, "-1 day", "declined")
    refused = await write(api, shop, person)
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "not_verified")
    await visited(seeder, shop, person)
    written = await write(api, shop, person, 5, "Kind people")
    assert (written.status_code, written.json()["verified"]) == (200, "visit")
    assert await texts(api, shop) == ["Kind people"]


async def test_an_online_order_counts_once_it_is_delivered(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    person = await seeder.user("buyer")
    product = await seeder.product(shop.store)
    variant = await seeder.variant(product, 50_000)
    stocked = await api.call(
        "POST",
        f"/v1/seller/variants/{variant.id}/stock/receipts",
        token=shop.owner.token,
        json={"quantity": 5},
        headers={"Idempotency-Key": "stock"},
    )
    assert stocked.status_code == 201
    placed = await api.call(
        "POST",
        "/v1/checkout",
        token=person.token,
        json={
            "store_id": str(shop.store.id),
            "lines": [{"variant_id": str(variant.id), "quantity": 1}],
            "delivery_address": "12 MG Road",
            "delivery_pin": "560001",
        },
        headers={"Idempotency-Key": "order"},
    )
    assert placed.status_code == 201, placed.text
    assert (await write(api, shop, person)).status_code == 403
    order = placed.json()
    await api.app.state.commerce.captures.record(
        order["payment"]["provider_order_id"], "pay_review_1", order["order"]["total_paise"]
    )
    for step in ("ship", "deliver"):
        path = f"/v1/seller/orders/{order['order']['id']}/{step}"
        assert (await api.call("POST", path, token=shop.owner.token)).is_success
    assert (await write(api, shop, person)).json()["verified"] == "order"


async def test_one_review_per_person_that_they_can_edit_and_delete(
    api: Api, seeder: Seeder
) -> None:
    shop = await open_shop(seeder)
    person, review_id = await customer_review(api, seeder, shop, 2, "Late")
    again = await write(api, shop, person, 5, "Made it right")
    assert (again.json()["id"], again.json()["edited"]) == (str(review_id), True)
    assert await texts(api, shop) == ["Made it right"]
    mine = await api.call("GET", shop.review, token=person.token)
    assert mine.json()["mine"]["mine"] is True
    other = await seeder.user("other")
    assert (await api.call("DELETE", shop.review, token=other.token)).status_code == 404
    assert (await api.call("DELETE", shop.review, token=person.token)).status_code == 204
    assert await texts(api, shop) == []


async def test_the_owner_and_an_admin_cannot_review(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    admin = await seeder.user("admin", admin=True)
    for person in (shop.owner, admin):
        await pickup(seeder, shop, person)
        assert (await write(api, shop, person)).status_code == 403


async def test_another_seller_reviews_as_a_customer(api: Api, seeder: Seeder) -> None:
    shop, other = await open_shop(seeder), await open_shop(seeder)
    await pickup(seeder, shop, other.owner)
    assert (await write(api, shop, other.owner)).status_code == 200


async def test_a_store_that_is_not_open_cannot_be_reviewed(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder, published=False)
    person = await seeder.user("buyer")
    await pickup(seeder, shop, person)
    assert (await write(api, shop, person)).status_code == 404
    assert await rating(api, shop) is None


@pytest.mark.parametrize(("stars", "body"), [(0, "x"), (6, "x"), (3, " "), (3, "a" * 1001)])
async def test_bad_ratings_and_texts_are_refused(
    api: Api, seeder: Seeder, stars: int, body: str
) -> None:
    shop = await open_shop(seeder)
    person = await seeder.user("buyer")
    await pickup(seeder, shop, person)
    assert (await write(api, shop, person, stars, body)).status_code == 422


async def test_ratings_filter_and_pages(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    for stars, body in ((5, "one"), (4, "two"), (4, "three")):
        await customer_review(api, seeder, shop, stars, body)
    found = await rating(api, shop)
    assert (found["average"], found["count"], found["members_only"]) == (4.3, 3, False)
    assert await texts(api, shop) == ["three", "two", "one"]
    assert await texts(api, shop, query="?rating=4") == ["three", "two"]
    first = (await api.call("GET", f"{shop.reviews}?limit=2")).json()
    assert [item["text"] for item in first["items"]] == ["three", "two"]
    assert await texts(api, shop, query=f"?limit=2&after={first['next']}") == ["one"]


async def test_a_review_never_names_its_author(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    person, _ = await customer_review(api, seeder, shop)
    for path in (shop.reviews, "/v1/seller/reviews", f"/s/{shop.store.slug}", "/seller/reviews"):
        shown = (await api.call("GET", path, token=shop.owner.token)).text
        assert "Good cloth" in shown
        assert str(person.email) not in shown
        assert str(person.user_id) not in shown


async def test_private_stores_show_reviews_to_members_only(api: Api, seeder: Seeder) -> None:
    hidden_prices = await open_shop(seeder, PriceVisibility.MEMBERS)
    private_shelf = await open_shop(seeder)
    await seeder.product(private_shelf.store, visibility=ProductVisibility.MEMBERS)
    stranger = await seeder.user("stranger")
    admin = await seeder.user("admin", admin=True)
    for shop in (hidden_prices, private_shelf):
        author, review_id = await customer_review(api, seeder, shop, 5, "Paid Rs 4321 only")
        for outsider in (ANONYMOUS, stranger):
            assert await texts(api, shop, outsider) == []
            page = await api.call("GET", f"/s/{shop.store.slug}", token=outsider.token)
            assert "4321" not in page.text
            assert "members only" in page.text.lower()
            found = await rating(api, shop, outsider)
            assert (found["count"], found["members_only"]) == (1, True)
        reported = await api.call(
            "POST",
            f"/v1/reviews/{review_id}/report",
            token=stranger.token,
            json={"reason": "spam"},
        )
        assert reported.status_code == 404
        for insider in (await member_of(seeder, shop), author, shop.owner, admin):
            assert await texts(api, shop, insider) == ["Paid Rs 4321 only"]


async def test_the_seller_posts_one_public_reply(api: Api, seeder: Seeder) -> None:
    shop, rival = await open_shop(seeder), await open_shop(seeder)
    person, review_id = await customer_review(api, seeder, shop)
    path = f"/v1/seller/reviews/{review_id}/reply"
    denied = await api.call("PUT", path, token=rival.owner.token, json={"text": "ha"})
    assert denied.status_code == 404
    for reply in ("Thanks", "Thank you"):
        sent = await api.call("PUT", path, token=shop.owner.token, json={"text": reply})
        assert sent.status_code == 204
    [item] = (await api.call("GET", shop.reviews)).json()["items"]
    assert item["reply"] == "Thank you"
    alerts = (await api.call("GET", "/v1/me/notifications", token=person.token)).json()
    assert [alert["title"] for alert in alerts] == [f"{shop.store.name} replied to your review"]
    received = (await api.call("GET", "/v1/me/notifications", token=shop.owner.token)).json()
    assert received[0]["title"] == "New review: 4 out of 5"


async def test_a_report_reaches_the_admin_who_hides_it_on_the_record(
    api: Api, seeder: Seeder
) -> None:
    shop = await open_shop(seeder)
    author, review_id = await customer_review(api, seeder, shop, 1, "Rude words")
    await customer_review(api, seeder, shop, 5, "Lovely")
    reporter = await seeder.user("reporter")
    admin = await seeder.user("admin", admin=True)
    report = f"/v1/reviews/{review_id}/report"
    body = {"reason": "Abusive"}
    assert (await api.call("POST", report, json=body)).status_code == 401
    assert (await api.call("POST", report, token=author.token, json=body)).status_code == 404
    for person in (reporter, reporter, shop.owner):
        sent = await api.call("POST", report, token=person.token, json=body)
        assert sent.status_code == 204
    refused = await api.call("GET", "/v1/admin/reviews", token=shop.owner.token)
    assert refused.status_code == 403
    [flagged] = (await api.call("GET", "/v1/admin/reviews", token=admin.token)).json()["items"]
    assert (flagged["store_name"], flagged["reasons"]) == (shop.store.name, ["Abusive", "Abusive"])
    act = f"/v1/admin/reviews/{review_id}"
    for _ in range(2):
        assert (await api.call("POST", f"{act}/hide", token=admin.token)).status_code == 204
    assert await texts(api, shop) == ["Lovely"]
    assert (await rating(api, shop))["average"] == 5.0
    assert (await api.call("GET", "/v1/admin/reviews", token=admin.token)).json()["items"] == []
    edited = await write(api, shop, author, 1, "More")
    assert (edited.status_code, edited.json()["error"]["code"]) == (409, "review_hidden")
    assert (await api.call("DELETE", shop.review, token=author.token)).status_code == 409
    listed = await api.call("GET", "/v1/admin/reviews?hidden=true", token=admin.token)
    assert [item["review"]["id"] for item in listed.json()["items"]] == [str(review_id)]
    assert (await api.call("POST", f"{act}/restore", token=admin.token)).status_code == 204
    assert await texts(api, shop) == ["Lovely", "Rude words"]
    audit = "SELECT action, actor_user_id FROM platform.audit_log WHERE subject_id = :id ORDER BY 1"
    assert await system(seeder, audit, id=review_id) == [
        ("review.hide", admin.user_id),
        ("review.restore", admin.user_id),
    ]


async def test_an_admin_can_keep_a_reported_review(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    _, review_id = await customer_review(api, seeder, shop)
    admin = await seeder.user("admin", admin=True)
    path = f"/v1/reviews/{review_id}/report"
    await api.call("POST", path, token=shop.owner.token, json={"reason": "I disagree"})
    kept = await api.call("POST", f"/v1/admin/reviews/{review_id}/dismiss", token=admin.token)
    assert kept.status_code == 204
    assert (await api.call("GET", "/v1/admin/reviews", token=admin.token)).json()["items"] == []
    assert await texts(api, shop) == ["Good cloth"]


async def test_writing_is_limited_to_ten_a_day(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    person = await seeder.user("buyer")
    await pickup(seeder, shop, person)
    codes = [(await write(api, shop, person, 4, f"Take {n}")).status_code for n in range(11)]
    assert codes == [200] * 10 + [429]


async def test_the_database_itself_guards_each_part_of_a_review(api: Api, seeder: Seeder) -> None:
    shop = await open_shop(seeder)
    author, review_id = await customer_review(api, seeder, shop)
    stranger = await seeder.user("stranger")
    seller = {"app.role": "seller", "app.user_id": shop.owner.user_id}
    seller["app.store_id"] = shop.store.id
    buyer = {"app.role": "buyer", "app.user_id": author.user_id}

    async def attempt(settings: Mapping[str, object], sql: str) -> int:
        async with seeder.engine.begin() as connection:
            for name, value in settings.items():
                await connection.execute(
                    text("SELECT set_config(:name, :value, true)"),
                    {"name": name, "value": str(value)},
                )
            result = await connection.execute(text(sql), {"id": review_id})
            return result.rowcount

    with pytest.raises(DBAPIError, match="belongs to someone else"):
        await attempt(seller, "UPDATE reviews.store_reviews SET rating = 5 WHERE id = :id")
    with pytest.raises(DBAPIError, match="belongs to someone else"):
        await attempt(seller, "UPDATE reviews.store_reviews SET hidden_at = now() WHERE id = :id")
    with pytest.raises(DBAPIError, match="belongs to someone else"):
        await attempt(buyer, ANSWER)
    with pytest.raises(DBAPIError, match="permission denied"):
        await attempt(
            buyer, "UPDATE reviews.store_reviews SET verified_by = 'order' WHERE id = :id"
        )
    outsider = {"app.role": "buyer", "app.user_id": stranger.user_id}
    assert await attempt(outsider, "DELETE FROM reviews.store_reviews WHERE id = :id") == 0
    assert await attempt(seller, "DELETE FROM reviews.store_reviews WHERE id = :id") == 0
    forged = (
        "INSERT INTO reviews.store_reviews (id, store_id, user_id, rating, body, verified_by, "
        "created_at, updated_at) SELECT gen_random_uuid(), store_id, platform.actor_user_id(), "
        "1, 'x', 'pickup', now(), now() FROM reviews.store_reviews WHERE id = :id"
    )
    with pytest.raises(DBAPIError, match="row-level security"):
        await attempt(outsider, forged)
