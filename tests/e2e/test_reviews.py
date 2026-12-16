import re
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect
from sqlalchemy import text

from haatly.stores.public import PriceVisibility, StoreStatus
from tests.e2e.conftest import LiveSite, new_context, shot, sign_in
from tests.e2e.test_journeys import stock_up
from tests.reviews.helpers import DEAL, system
from tests.world import Actor, Seeder

pytestmark = pytest.mark.e2e


def seed(site: LiveSite) -> dict[str, Any]:
    async def work(seeder: Seeder) -> dict[str, Any]:
        owner, trader = await seeder.user("owner"), await seeder.user("trader")
        store = await seeder.store(
            owner, StoreStatus.ACTIVE, published=True, prices=PriceVisibility.PUBLIC
        )
        hidden = await seeder.store(trader, StoreStatus.ACTIVE, published=False)
        await system(seeder, DEAL, buyer=hidden.id, seller=store.id, status="dispatched")
        async with seeder.engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.role', 'system', true)"))
            await connection.execute(text("DELETE FROM platform.rate_limit_counters"))
        saree = await seeder.product(store, title="Review saree", category="sarees")
        option = await seeder.variant(saree, 250_000, size="Free size", colour="red")
        return {
            "owner": owner,
            "trader": trader,
            "store": store,
            "hidden": hidden,
            "saree": saree,
            "option": option,
            "buyer": await seeder.user("buyer"),
            "reader": await seeder.user("reader"),
            "admin": await seeder.user("admin", admin=True),
        }

    return site.seed(work)


def signed_in(browser: Browser, site: LiveSite, actor: Actor, *, mobile: bool) -> Page:
    page = new_context(browser, site, mobile=mobile).new_page()
    page.on("dialog", lambda dialog: dialog.accept())
    page.on("pageerror", lambda error: pytest.fail(f"page error: {error}"))
    sign_in(page, str(actor.email))
    return page


def collect_a_pickup(buyer: Page, seller: Page, slug: str, product_id: object) -> None:
    buyer.goto(f"/s/{slug}")
    buyer.get_by_role("button", name="Ask to join").click()
    expect(buyer.get_by_text("Request sent.")).to_be_visible()
    seller.goto("/seller/members")
    seller.get_by_role("button", name="Approve").first.click()
    expect(seller.get_by_text("Member, no end date")).to_be_visible()
    buyer.goto(f"/p/{product_id}")
    buyer.get_by_text("Free size").first.click()
    buyer.get_by_role("button", name="Add to bag").click()
    expect(buyer.locator("#stamp-toast")).to_contain_text("Added")
    buyer.goto("/bag")
    buyer.get_by_role("main").get_by_role("button", name=re.compile("Order to pick up")).click()
    buyer.wait_for_url("**/account/pickups**")
    for label in ("Accept order", "Mark ready to collect", "Collected and paid"):
        seller.goto("/seller/pickups")
        seller.get_by_role("button", name=label).click()
        expect(seller.get_by_role("button", name=label)).to_have_count(0)


def write_and_edit(buyer: Page, slug: str) -> None:
    buyer.goto("/account/pickups")
    buyer.get_by_role("link", name="Review this store").click()
    buyer.get_by_text("4 ★", exact=True).click()
    buyer.get_by_label("Your review", exact=True).fill("Colour held after three washes.")
    shot(buyer, "review-form")
    buyer.get_by_role("button", name="Post review").click()
    buyer.wait_for_url(f"**/s/{slug}**")
    expect(buyer.get_by_text("Colour held after three washes.")).to_be_visible()
    expect(buyer.get_by_text("Verified: picked up")).to_be_visible()
    buyer.get_by_role("link", name="Edit your review").click()
    buyer.get_by_label("Your review", exact=True).fill("Colour held after four washes.")
    buyer.get_by_role("button", name="Save changes").click()
    expect(buyer.get_by_text("Colour held after four washes.")).to_be_visible()


def reply_as_seller(seller: Page) -> None:
    seller.goto("/seller")
    seller.get_by_role("link", name="Reviews", exact=True).click()
    seller.get_by_text("Reply", exact=True).click()
    seller.get_by_label("Public reply").fill("Thank you. Come again.")
    seller.get_by_role("button", name="Post reply").click()
    expect(seller.locator(".counter-entry")).to_contain_text("Come again")
    shot(seller, "review-seller")


def read_and_report(reader: Page, name: str, slug: str) -> None:
    reader.goto(f"/stores?q={name}")
    expect(reader.get_by_role("main")).to_contain_text("4.0")
    shot(reader, "review-cards")
    reader.locator(f"main a[href='/s/{slug}']").click()
    reader.get_by_label("4 stars").click()
    expect(reader.get_by_text("Thank you. Come again.")).to_be_visible()
    shot(reader, "review-store")
    reader.get_by_label("1 star").click()
    expect(reader.get_by_text("No 1-star reviews.")).to_be_visible()
    reader.get_by_label("Filter by rating").get_by_role("link", name="All").click()
    reader.locator("#reviews summary", has_text="Report").click()
    reader.get_by_label("What is wrong with it?").fill("Not true")
    reader.get_by_role("button", name="Send report").click()
    expect(reader.locator("#stamp-toast")).to_contain_text("Reported")


def moderate(admin: Page, reader: Page, slug: str) -> None:
    admin.goto("/admin")
    admin.get_by_role("link", name="Reviews", exact=True).click()
    expect(admin.get_by_text("Not true")).to_be_visible()
    shot(admin, "review-admin")
    admin.get_by_role("button", name="Hide review").click()
    expect(admin.get_by_text("No reported reviews.")).to_be_visible()
    reader.goto(f"/s/{slug}")
    expect(reader.get_by_text("Colour held after four washes.")).to_have_count(0)
    admin.get_by_role("link", name="Hidden", exact=True).click()
    admin.get_by_role("button", name="Show it again").click()
    expect(admin.get_by_text("No hidden reviews.")).to_be_visible()
    admin.goto("/admin/audit")
    expect(admin.get_by_text("review.hide").first).to_be_visible()


def test_reviews_by_clicking(browser: Browser, site: LiveSite, viewport: str) -> None:
    world = seed(site)
    stock_up(site, world["owner"], [world["option"].id])
    mobile = viewport == "mobile"
    store = world["store"]
    buyer = signed_in(browser, site, world["buyer"], mobile=mobile)
    seller = signed_in(browser, site, world["owner"], mobile=mobile)
    reader = signed_in(browser, site, world["reader"], mobile=mobile)
    admin = signed_in(browser, site, world["admin"], mobile=mobile)

    collect_a_pickup(buyer, seller, store.slug, world["saree"].id)
    write_and_edit(buyer, store.slug)
    reply_as_seller(seller)
    read_and_report(reader, store.name, store.slug)
    moderate(admin, reader, store.slug)
    buyer.goto("/account")
    buyer.get_by_role("link", name=re.compile("Your reviews")).click()
    buyer.get_by_role("button", name="Delete").click()
    expect(buyer.get_by_text("No reviews yet")).to_be_visible()
    for page in (buyer, seller, reader, admin):
        page.context.close()


def test_trade_reviews_by_clicking(browser: Browser, site: LiveSite, viewport: str) -> None:
    world = seed(site)
    mobile = viewport == "mobile"
    seller = signed_in(browser, site, world["owner"], mobile=mobile)
    trader = signed_in(browser, site, world["trader"], mobile=mobile)
    reader = signed_in(browser, site, world["reader"], mobile=mobile)
    sender = world["hidden"].name
    seller.goto("/seller/trade/orders")
    expect(seller.get_by_role("link", name=sender, exact=True)).to_be_visible()
    seller.get_by_role("button", name="Mark completed").click()
    shot(seller, "maal-parchi-sender")
    seller.get_by_role("link", name=f"Review {sender}").click()
    expect(seller.get_by_role("heading", name=sender, exact=True)).to_be_visible()
    expect(seller.get_by_text("not published right now")).to_be_visible()
    seller.get_by_text("5 ★", exact=True).click()
    seller.get_by_label("Your review", exact=True).fill("Paid on the day.")
    seller.get_by_role("button", name="Post trade review").click()
    expect(seller.locator("ol")).to_contain_text("Paid on the day.")
    expect(seller.get_by_text("Verified: maal order")).to_be_visible()
    shot(seller, "trade-review")
    trader.goto("/notifications")
    trader.get_by_text("reviewed you as a trade partner").click()
    expect(trader.get_by_text("Paid on the day.")).to_be_visible()
    trader.goto("/seller/trade/orders")
    trader.get_by_role("link", name=f"Review {world['store'].name}").click()
    trader.get_by_text("3 ★", exact=True).click()
    trader.get_by_label("Your review", exact=True).fill("Two pieces short.")
    trader.get_by_role("button", name="Post trade review").click()
    expect(trader.locator("ol")).to_contain_text("Two pieces short.")
    reader.goto(f"/s/{world['store'].slug}")
    expect(reader.get_by_role("heading", name="Reviews")).to_be_visible()
    expect(reader.get_by_text("Two pieces short.")).to_have_count(0)
    for page in (seller, trader, reader):
        page.context.close()
