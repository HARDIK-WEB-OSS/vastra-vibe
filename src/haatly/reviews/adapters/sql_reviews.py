from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, TextClause, delete, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from haatly.reviews.adapters.tables import review_reports, store_reviews, trade_reviews
from haatly.reviews.app.reviews import Slice
from haatly.reviews.domain.model import (
    Entry,
    Evidence,
    NamedReview,
    Report,
    ShopLabel,
    StoreRating,
    StoreReview,
    TradeReview,
)

BOOK_LIMIT = 100
COLUMNS = (
    "entry.id, entry.store_id, entry.user_id, entry.rating, entry.body, entry.verified_by, "
    "entry.created_at, entry.updated_at, entry.reply, entry.replied_at, entry.hidden_at"
)
WINDOW = """
(CAST(:rating AS smallint) IS NULL OR entry.rating = CAST(:rating AS smallint))
AND (CAST(:at AS timestamptz) IS NULL
    OR (entry.created_at, entry.id) < (CAST(:at AS timestamptz), CAST(:id AS uuid)))
ORDER BY entry.created_at DESC, entry.id DESC LIMIT :limit
"""
WAITING = """
EXISTS (SELECT 1 FROM reviews.review_reports AS flag
        WHERE flag.review_id = entry.id AND flag.resolved_at IS NULL)
"""


def listing(condition: str) -> TextClause:
    return text(
        f"SELECT {COLUMNS} FROM reviews.store_reviews AS entry "  # noqa: S608
        f"WHERE {condition} AND {WINDOW}"
    )


def flagged(condition: str, waiting: str) -> TextClause:
    return text(
        f"SELECT {COLUMNS}, shop.name, shop.slug, "  # noqa: S608
        "ARRAY(SELECT flag.reason FROM reviews.review_reports AS flag "
        f"WHERE flag.review_id = entry.id{waiting} ORDER BY flag.created_at) AS reasons "
        "FROM reviews.store_reviews AS entry "
        "JOIN stores.stores AS shop ON shop.id = entry.store_id "
        f"WHERE {condition} AND {WINDOW}"
    )


OF_STORE = listing("entry.store_id = :store_id AND entry.hidden_at IS NULL")
RECEIVED = listing("entry.store_id = :store_id")
REPORTED = flagged(WAITING, " AND flag.resolved_at IS NULL")
HIDDEN = flagged("entry.hidden_at IS NOT NULL", "")
BY_USER = text(
    f"SELECT {COLUMNS}, shop.name, shop.slug, ARRAY[]::text[] AS reasons "  # noqa: S608
    "FROM reviews.store_reviews AS entry "
    "LEFT JOIN stores.directory AS shop ON shop.id = entry.store_id "
    f"WHERE entry.user_id = :user_id AND {WINDOW}"
)
ONE = text(
    f"SELECT {COLUMNS} FROM reviews.store_reviews AS entry WHERE entry.id = :id"  # noqa: S608
)
MINE = text(
    f"SELECT {COLUMNS} FROM reviews.store_reviews AS entry "  # noqa: S608
    "WHERE entry.store_id = :store_id AND entry.user_id = :user_id"
)
RATINGS = text("SELECT store_id, average, amount, members_only FROM reviews.ratings(:ids)")
IS_LIVE = text("SELECT stores.is_live(:store_id)")
EVIDENCE = text("SELECT reviews.evidence(:store_id)")
TRADE_SUMMARY = text("""
SELECT round(avg(rating), 1) AS average, count(*) AS amount
FROM reviews.trade_reviews WHERE to_store_id = :store_id
""")
TRADE_BOOK = text("""
SELECT entry.id, entry.from_store_id, entry.to_store_id, entry.rating, entry.body,
       entry.created_at, entry.updated_at, author.name AS author
FROM reviews.trade_reviews AS entry
LEFT JOIN reviews.trade_authors(:store_id) AS author ON author.store_id = entry.from_store_id
WHERE entry.to_store_id = :store_id
ORDER BY entry.created_at DESC, entry.id DESC LIMIT :limit
""")
TRADE_MINE = text("""
SELECT id, from_store_id, to_store_id, rating, body, created_at, updated_at, '' AS author
FROM reviews.trade_reviews WHERE from_store_id = :mine AND to_store_id = :other
""")
TRADED = text("SELECT reviews.traded(:one, :other)")
KNOWN_STORE = text("SELECT count(*) FROM trade.partners(ARRAY[CAST(:store_id AS uuid)])")


def review_from(row: Row[Any]) -> StoreReview:
    return StoreReview(
        row.id,
        row.store_id,
        row.user_id,
        Entry(row.rating, row.body),
        Evidence(row.verified_by),
        row.created_at,
        row.updated_at,
        row.reply,
        row.replied_at,
        row.hidden_at,
    )


def named_from(row: Row[Any]) -> NamedReview:
    shop = None if row.name is None else ShopLabel(row.name, row.slug)
    return NamedReview(review_from(row), shop, tuple(row.reasons))


def trade_from(row: Row[Any]) -> TradeReview:
    return TradeReview(
        row.id,
        row.from_store_id,
        row.to_store_id,
        Entry(row.rating, row.body),
        row.created_at,
        row.updated_at,
        "A store" if row.author is None else row.author,
    )


def window(part: Slice) -> dict[str, Any]:
    return {
        "rating": part.rating,
        "at": None if part.after is None else part.after.created_at,
        "id": None if part.after is None else part.after.id,
        "limit": part.limit + 1,
    }


def average_of(value: Any) -> float | None:
    return None if value is None else float(value)


class SqlStoreReviewRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection

    async def ratings(self, store_ids: Sequence[UUID]) -> Sequence[StoreRating]:
        rows = await self.connection.execute(RATINGS, {"ids": list(store_ids)})
        return [
            StoreRating(row.store_id, average_of(row.average), row.amount, row.members_only)
            for row in rows
        ]

    async def store_is_live(self, store_id: UUID) -> bool:
        return bool(await self.connection.scalar(IS_LIVE, {"store_id": store_id}))

    async def evidence(self, store_id: UUID) -> Evidence | None:
        found = await self.connection.scalar(EVIDENCE, {"store_id": store_id})
        return None if found is None else Evidence(found)

    async def entries(self, query: TextClause, params: dict[str, Any]) -> list[StoreReview]:
        return [review_from(row) for row in await self.connection.execute(query, params)]

    async def named(self, query: TextClause, params: dict[str, Any]) -> list[NamedReview]:
        return [named_from(row) for row in await self.connection.execute(query, params)]

    async def of_store(self, store_id: UUID, part: Slice) -> Sequence[StoreReview]:
        return await self.entries(OF_STORE, {"store_id": store_id, **window(part)})

    async def received(self, store_id: UUID, part: Slice) -> Sequence[StoreReview]:
        return await self.entries(RECEIVED, {"store_id": store_id, **window(part)})

    async def by_user(self, user_id: UUID, part: Slice) -> Sequence[NamedReview]:
        return await self.named(BY_USER, {"user_id": user_id, **window(part)})

    async def reported(self, part: Slice) -> Sequence[NamedReview]:
        return await self.named(REPORTED, window(part))

    async def hidden(self, part: Slice) -> Sequence[NamedReview]:
        return await self.named(HIDDEN, window(part))

    async def get(self, review_id: UUID) -> StoreReview | None:
        found = await self.entries(ONE, {"id": review_id})
        return found[0] if found else None

    async def mine(self, store_id: UUID, user_id: UUID) -> StoreReview | None:
        found = await self.entries(MINE, {"store_id": store_id, "user_id": user_id})
        return found[0] if found else None

    async def add(self, review: StoreReview) -> None:
        await self.connection.execute(
            insert(store_reviews)
            .values(
                id=review.id,
                store_id=review.store_id,
                user_id=review.user_id,
                rating=review.entry.rating,
                body=review.entry.body,
                verified_by=review.verified_by.value,
                created_at=review.created_at,
                updated_at=review.updated_at,
            )
            .on_conflict_do_nothing()
        )

    async def change(self, review_id: UUID, **values: object) -> None:
        await self.connection.execute(
            update(store_reviews).where(store_reviews.c.id == review_id).values(**values)
        )

    async def edit(self, review_id: UUID, entry: Entry, at: datetime) -> None:
        await self.change(review_id, rating=entry.rating, body=entry.body, updated_at=at)

    async def remove(self, review_id: UUID) -> None:
        await self.connection.execute(delete(store_reviews).where(store_reviews.c.id == review_id))

    async def reply(self, review_id: UUID, reply: str, at: datetime) -> None:
        await self.change(review_id, reply=reply, replied_at=at)

    async def set_hidden(self, review_id: UUID, at: datetime | None) -> None:
        await self.change(review_id, hidden_at=at)

    async def report(self, report: Report) -> None:
        await self.connection.execute(
            insert(review_reports)
            .values(
                id=report.id,
                review_id=report.review_id,
                user_id=report.user_id,
                reason=report.reason,
                created_at=report.created_at,
            )
            .on_conflict_do_nothing()
        )

    async def resolve_reports(self, review_id: UUID, at: datetime) -> int:
        result = await self.connection.execute(
            update(review_reports)
            .where(review_reports.c.review_id == review_id, review_reports.c.resolved_at.is_(None))
            .values(resolved_at=at)
        )
        return result.rowcount


class SqlTradeReviewRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection

    async def book(self, store_id: UUID) -> tuple[float | None, int, Sequence[TradeReview]]:
        summary = (await self.connection.execute(TRADE_SUMMARY, {"store_id": store_id})).one()
        params = {"store_id": store_id, "limit": BOOK_LIMIT}
        rows = await self.connection.execute(TRADE_BOOK, params)
        return average_of(summary.average), summary.amount, [trade_from(row) for row in rows]

    async def visible_store(self, store_id: UUID) -> bool:
        return bool(await self.connection.scalar(KNOWN_STORE, {"store_id": store_id}))

    async def traded(self, one: UUID, other: UUID) -> bool:
        return bool(await self.connection.scalar(TRADED, {"one": one, "other": other}))

    async def mine(self, mine: UUID, other: UUID) -> TradeReview | None:
        params = {"mine": mine, "other": other}
        row = (await self.connection.execute(TRADE_MINE, params)).first()
        return None if row is None else trade_from(row)

    async def add(self, review: TradeReview) -> None:
        await self.connection.execute(
            insert(trade_reviews)
            .values(
                id=review.id,
                from_store_id=review.from_store_id,
                to_store_id=review.to_store_id,
                rating=review.entry.rating,
                body=review.entry.body,
                created_at=review.created_at,
                updated_at=review.updated_at,
            )
            .on_conflict_do_nothing()
        )

    async def edit(self, review_id: UUID, entry: Entry, at: datetime) -> None:
        await self.connection.execute(
            update(trade_reviews)
            .where(trade_reviews.c.id == review_id)
            .values(rating=entry.rating, body=entry.body, updated_at=at)
        )

    async def remove(self, review_id: UUID) -> None:
        await self.connection.execute(delete(trade_reviews).where(trade_reviews.c.id == review_id))
