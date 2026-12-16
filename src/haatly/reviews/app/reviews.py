from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, Self
from uuid import UUID

from haatly.platform.kernel import (
    ActorRole,
    AuditAction,
    Clock,
    Cursor,
    IdSource,
    Page,
    RateLimiter,
    RateLimitRule,
    TenantContext,
    UnitOfWork,
    page_of,
    record_audit,
)
from haatly.reviews.domain.model import (
    MAX_REASON_LENGTH,
    Entry,
    Evidence,
    Moderation,
    NamedReview,
    NotVerifiedError,
    Report,
    ReviewHiddenError,
    ReviewNotFoundError,
    Standing,
    StoreRating,
    StoreReview,
    TradeBook,
    TradeReview,
    checked_text,
)

WRITING = RateLimitRule("reviews.write", 10, timedelta(days=1))
REPORTING = RateLimitRule("reviews.report", 20, timedelta(days=1))


@dataclass(frozen=True)
class Slice:
    limit: int
    after: Cursor | None = None
    rating: int | None = None


class StoreReviewRepository(Protocol):
    async def ratings(self, store_ids: Sequence[UUID]) -> Sequence[StoreRating]: ...

    async def store_is_live(self, store_id: UUID) -> bool: ...

    async def evidence(self, store_id: UUID) -> Evidence | None: ...

    async def of_store(self, store_id: UUID, part: Slice) -> Sequence[StoreReview]: ...

    async def received(self, store_id: UUID, part: Slice) -> Sequence[StoreReview]: ...

    async def by_user(self, user_id: UUID, part: Slice) -> Sequence[NamedReview]: ...

    async def reported(self, part: Slice) -> Sequence[NamedReview]: ...

    async def hidden(self, part: Slice) -> Sequence[NamedReview]: ...

    async def get(self, review_id: UUID) -> StoreReview | None: ...

    async def mine(self, store_id: UUID, user_id: UUID) -> StoreReview | None: ...

    async def add(self, review: StoreReview) -> None: ...

    async def edit(self, review_id: UUID, entry: Entry, at: datetime) -> None: ...

    async def remove(self, review_id: UUID) -> None: ...

    async def reply(self, review_id: UUID, reply: str, at: datetime) -> None: ...

    async def set_hidden(self, review_id: UUID, at: datetime | None) -> None: ...

    async def report(self, report: Report) -> None: ...

    async def resolve_reports(self, review_id: UUID, at: datetime) -> int: ...


class TradeReviewRepository(Protocol):
    async def book(self, store_id: UUID) -> tuple[float | None, int, Sequence[TradeReview]]: ...

    async def visible_store(self, store_id: UUID) -> bool: ...

    async def traded(self, one: UUID, other: UUID) -> bool: ...

    async def mine(self, mine: UUID, other: UUID) -> TradeReview | None: ...

    async def add(self, review: TradeReview) -> None: ...

    async def edit(self, review_id: UUID, entry: Entry, at: datetime) -> None: ...

    async def remove(self, review_id: UUID) -> None: ...


class ReviewsUnitOfWork(UnitOfWork, Protocol):
    @property
    def reviews(self) -> StoreReviewRepository: ...

    @property
    def trade(self) -> TradeReviewRepository: ...

    async def __aenter__(self) -> Self: ...


class ReviewsUnitOfWorkFactory(Protocol):
    def __call__(self, context: TenantContext) -> ReviewsUnitOfWork: ...


def person(context: TenantContext) -> UUID:
    if context.user_id is None or context.role not in {ActorRole.BUYER, ActorRole.SELLER}:
        raise NotVerifiedError
    return context.user_id


def own_store(context: TenantContext) -> UUID:
    if context.role is not ActorRole.SELLER or context.store_id is None:
        raise ReviewNotFoundError
    return context.store_id


def must_be_admin(context: TenantContext) -> None:
    if context.role is not ActorRole.ADMIN:
        raise ReviewNotFoundError


def review_key(review: StoreReview) -> Cursor:
    return Cursor(review.created_at, review.id)


def named_key(named: NamedReview) -> Cursor:
    return review_key(named.review)


async def apply(
    uow: ReviewsUnitOfWork, review: StoreReview, action: Moderation, now: datetime
) -> bool:
    changed = False
    if action is Moderation.HIDE and not review.hidden:
        await uow.reviews.set_hidden(review.id, now)
        changed = True
    if action is Moderation.RESTORE:
        if review.hidden:
            await uow.reviews.set_hidden(review.id, None)
        return review.hidden
    return await uow.reviews.resolve_reports(review.id, now) > 0 or changed


@dataclass
class Reviews:
    uow_factory: ReviewsUnitOfWorkFactory
    ids: IdSource
    clock: Clock
    limiter: RateLimiter

    async def ratings(
        self, context: TenantContext, store_ids: Sequence[UUID]
    ) -> Sequence[StoreRating]:
        async with self.uow_factory(context) as uow:
            return await uow.reviews.ratings(store_ids)

    async def of_store(
        self, context: TenantContext, store_id: UUID, part: Slice
    ) -> Page[StoreReview]:
        async with self.uow_factory(context) as uow:
            rows = await uow.reviews.of_store(store_id, part)
        return page_of(rows, part.limit, review_key)

    async def standing(self, context: TenantContext, store_id: UUID) -> Standing:
        if context.user_id is None:
            raise ReviewNotFoundError
        async with self.uow_factory(context) as uow:
            mine = await uow.reviews.mine(store_id, context.user_id)
            return Standing(mine, await uow.reviews.evidence(store_id))

    async def by_me(self, context: TenantContext, part: Slice) -> Page[NamedReview]:
        if context.user_id is None:
            raise ReviewNotFoundError
        async with self.uow_factory(context) as uow:
            rows = await uow.reviews.by_user(context.user_id, part)
        return page_of(rows, part.limit, named_key)

    async def must_allow(self, context: TenantContext, store_id: UUID) -> Standing:
        person(context)
        standing = await self.standing(context, store_id)
        if standing.can_write:
            return standing
        if standing.mine is not None:
            raise ReviewHiddenError
        async with self.uow_factory(context) as uow:
            live = await uow.reviews.store_is_live(store_id)
        raise NotVerifiedError if live else ReviewNotFoundError

    async def write(
        self, context: TenantContext, store_id: UUID, rating: int, body: str
    ) -> StoreReview:
        entry = Entry.of(rating, body)
        user_id = person(context)
        standing = await self.must_allow(context, store_id)
        await self.limiter.enforce(WRITING, str(user_id))
        now = self.clock.now()
        async with self.uow_factory(context) as uow:
            if standing.mine is not None:
                await uow.reviews.edit(standing.mine.id, entry, now)
            elif standing.evidence is not None:
                review = StoreReview(
                    self.ids.new_id(), store_id, user_id, entry, standing.evidence, now, now
                )
                await uow.reviews.add(review)
            written = await uow.reviews.mine(store_id, user_id)
        if written is None:
            raise ReviewNotFoundError
        return written

    async def remove(self, context: TenantContext, store_id: UUID) -> None:
        user_id = person(context)
        async with self.uow_factory(context) as uow:
            mine = await uow.reviews.mine(store_id, user_id)
            if mine is None:
                raise ReviewNotFoundError
            if mine.hidden:
                raise ReviewHiddenError
            await uow.reviews.remove(mine.id)

    async def report(self, context: TenantContext, review_id: UUID, reason: str) -> None:
        cleaned = checked_text(reason, "reason", MAX_REASON_LENGTH)
        if context.user_id is None:
            raise ReviewNotFoundError
        user_id = context.user_id
        async with self.uow_factory(context) as uow:
            review = await uow.reviews.get(review_id)
        if review is None or review.hidden or review.user_id == user_id:
            raise ReviewNotFoundError
        await self.limiter.enforce(REPORTING, str(user_id))
        filed = Report(self.ids.new_id(), review_id, user_id, cleaned, self.clock.now())
        async with self.uow_factory(context) as uow:
            await uow.reviews.report(filed)

    async def received(self, context: TenantContext, part: Slice) -> Page[StoreReview]:
        mine = own_store(context)
        async with self.uow_factory(context) as uow:
            rows = await uow.reviews.received(mine, part)
        return page_of(rows, part.limit, review_key)

    async def reply(self, context: TenantContext, review_id: UUID, reply: str) -> None:
        cleaned = checked_text(reply)
        mine = own_store(context)
        async with self.uow_factory(context) as uow:
            review = await uow.reviews.get(review_id)
            if review is None or review.store_id != mine:
                raise ReviewNotFoundError
            await uow.reviews.reply(review_id, cleaned, self.clock.now())

    async def flagged(self, context: TenantContext, hidden: bool, part: Slice) -> Page[NamedReview]:
        must_be_admin(context)
        async with self.uow_factory(context) as uow:
            if hidden:
                rows = await uow.reviews.hidden(part)
            else:
                rows = await uow.reviews.reported(part)
        return page_of(rows, part.limit, named_key)

    async def moderate(self, context: TenantContext, review_id: UUID, action: Moderation) -> None:
        must_be_admin(context)
        async with self.uow_factory(context) as uow:
            review = await uow.reviews.get(review_id)
            if review is None:
                raise ReviewNotFoundError
            if await apply(uow, review, action, self.clock.now()):
                details = {"store_id": str(review.store_id)}
                what = AuditAction(f"review.{action.value}", "review", review_id, details)
                await record_audit(uow, self.ids, self.clock, what)


@dataclass
class TradeReviews:
    uow_factory: ReviewsUnitOfWorkFactory
    ids: IdSource
    clock: Clock
    limiter: RateLimiter

    async def book(self, context: TenantContext, store_id: UUID) -> TradeBook:
        mine = own_store(context)
        async with self.uow_factory(context) as uow:
            if not await uow.trade.visible_store(store_id):
                raise ReviewNotFoundError
            average, count, reviews = await uow.trade.book(store_id)
            written = await uow.trade.mine(mine, store_id)
            can_write = store_id != mine and await uow.trade.traded(mine, store_id)
        return TradeBook(average, count, tuple(reviews), written, can_write)

    async def write(self, context: TenantContext, store_id: UUID, rating: int, body: str) -> None:
        entry = Entry.of(rating, body)
        mine = own_store(context)
        async with self.uow_factory(context) as uow:
            written = await uow.trade.mine(mine, store_id)
            if written is None and not await uow.trade.traded(mine, store_id):
                visible = await uow.trade.visible_store(store_id)
                raise NotVerifiedError if visible else ReviewNotFoundError
        await self.limiter.enforce(WRITING, str(person(context)))
        now = self.clock.now()
        async with self.uow_factory(context) as uow:
            if written is not None:
                await uow.trade.edit(written.id, entry, now)
                return
            review = TradeReview(self.ids.new_id(), mine, store_id, entry, now, now)
            await uow.trade.add(review)

    async def remove(self, context: TenantContext, store_id: UUID) -> None:
        mine = own_store(context)
        async with self.uow_factory(context) as uow:
            written = await uow.trade.mine(mine, store_id)
            if written is None:
                raise ReviewNotFoundError
            await uow.trade.remove(written.id)
