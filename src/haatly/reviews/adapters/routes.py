from collections.abc import Awaitable
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field

from haatly.platform.public import (
    ApiError,
    NulStripped,
    PageAfter,
    PageSize,
    bounded,
    examples,
    page_body,
)
from haatly.reviews.app.reviews import Reviews, Slice, TradeReviews
from haatly.reviews.domain.model import (
    HIGHEST_RATING,
    LOWEST_RATING,
    MAX_REASON_LENGTH,
    MAX_REVIEW_LENGTH,
    Evidence,
    InvalidReviewError,
    Moderation,
    NamedReview,
    NotVerifiedError,
    ReviewHiddenError,
    ReviewNotFoundError,
    StoreReview,
    TradeReview,
)
from haatly.stores.public import AdminContextDep, ContextDep, SellerContextDep, UserContextDep

router = APIRouter(tags=["reviews"])
Stars = Annotated[int, Field(ge=LOWEST_RATING, le=HIGHEST_RATING, strict=True)]
StarFilter = Annotated[int | None, Query(ge=LOWEST_RATING, le=HIGHEST_RATING)]
ReviewText = Annotated[str, NulStripped, bounded(MAX_REVIEW_LENGTH)]
ReasonText = Annotated[str, NulStripped, bounded(MAX_REASON_LENGTH)]
StoreIds = Annotated[list[UUID], Query(min_length=1, max_length=100)]


def reviews_of(request: Request) -> Reviews:
    reviews: Reviews = request.app.state.reviews
    return reviews


def trade_reviews_of(request: Request) -> TradeReviews:
    reviews: TradeReviews = request.app.state.trade_reviews
    return reviews


def slice_of(after: PageAfter, rating: StarFilter = None, limit: PageSize = 20) -> Slice:
    return Slice(limit, after, rating)


SliceDep = Annotated[Slice, Depends(slice_of)]
ReviewsDep = Annotated[Reviews, Depends(reviews_of)]
TradeReviewsDep = Annotated[TradeReviews, Depends(trade_reviews_of)]


async def done[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ReviewNotFoundError as error:
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "not found") from error
    except NotVerifiedError as error:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "not_verified",
            "you can review after a completed pickup, visit or order",
        ) from error
    except ReviewHiddenError as error:
        raise ApiError(
            status.HTTP_409_CONFLICT, "review_hidden", "an administrator hid this review"
        ) from error
    except InvalidReviewError as error:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", f"check the {error.field}"
        ) from error


class ReviewIn(BaseModel):
    model_config = examples({"rating": 4, "text": "Honest weaver, the colours held up"})
    rating: Stars
    text: ReviewText


class ReportIn(BaseModel):
    model_config = examples({"reason": "This is not about the store"})
    reason: ReasonText


class ReplyIn(BaseModel):
    model_config = examples({"text": "Thank you, come again"})
    text: ReviewText


class RatingOut(BaseModel):
    store_id: UUID
    average: float | None
    count: int
    members_only: bool


class ReviewOut(BaseModel):
    id: UUID
    store_id: UUID
    rating: int
    text: str
    verified: Evidence
    created_at: datetime
    edited: bool
    reply: str | None
    replied_at: datetime | None
    hidden: bool
    mine: bool

    @classmethod
    def of(cls, review: StoreReview, reader: UUID | None) -> "ReviewOut":
        return cls(
            id=review.id,
            store_id=review.store_id,
            rating=review.entry.rating,
            text=review.entry.body,
            verified=review.verified_by,
            created_at=review.created_at,
            edited=review.edited,
            reply=review.reply,
            replied_at=review.replied_at,
            hidden=review.hidden,
            mine=reader is not None and review.user_id == reader,
        )


class NamedReviewOut(BaseModel):
    review: ReviewOut
    store_name: str | None
    store_slug: str | None
    reasons: list[str]

    @classmethod
    def of(cls, named: NamedReview, reader: UUID | None) -> "NamedReviewOut":
        return cls(
            review=ReviewOut.of(named.review, reader),
            store_name=None if named.shop is None else named.shop.name,
            store_slug=None if named.shop is None else named.shop.slug,
            reasons=list(named.reasons),
        )


class StandingOut(BaseModel):
    mine: ReviewOut | None
    evidence: Evidence | None
    can_write: bool


class TradeReviewOut(BaseModel):
    id: UUID
    from_store_id: UUID
    author: str
    rating: int
    text: str
    created_at: datetime
    edited: bool
    mine: bool

    @classmethod
    def of(cls, review: TradeReview, reader: UUID | None) -> "TradeReviewOut":
        return cls(
            id=review.id,
            from_store_id=review.from_store_id,
            author=review.author,
            rating=review.entry.rating,
            text=review.entry.body,
            created_at=review.created_at,
            edited=review.edited,
            mine=review.from_store_id == reader,
        )


class TradeBookOut(BaseModel):
    average: float | None
    count: int
    can_write: bool
    mine: TradeReviewOut | None
    items: list[TradeReviewOut]


@router.get("/ratings")
async def ratings(store_id: StoreIds, context: ContextDep, reviews: ReviewsDep) -> list[RatingOut]:
    return [
        RatingOut(
            store_id=found.store_id,
            average=found.average,
            count=found.count,
            members_only=found.members_only,
        )
        for found in await reviews.ratings(context, store_id)
    ]


@router.get("/stores/{store_id}/reviews")
async def store_reviews(
    store_id: UUID,
    context: ContextDep,
    reviews: ReviewsDep,
    part: SliceDep,
) -> dict[str, Any]:
    page = await done(reviews.of_store(context, store_id, part))
    return page_body(page, lambda review: ReviewOut.of(review, context.user_id))


@router.get("/stores/{store_id}/review")
async def my_standing(store_id: UUID, context: UserContextDep, reviews: ReviewsDep) -> StandingOut:
    standing = await done(reviews.standing(context, store_id))
    mine = None if standing.mine is None else ReviewOut.of(standing.mine, context.user_id)
    return StandingOut(mine=mine, evidence=standing.evidence, can_write=standing.can_write)


@router.put("/stores/{store_id}/review")
async def write_review(
    store_id: UUID, body: ReviewIn, context: UserContextDep, reviews: ReviewsDep
) -> ReviewOut:
    written = await done(reviews.write(context, store_id, body.rating, body.text))
    return ReviewOut.of(written, context.user_id)


@router.delete("/stores/{store_id}/review", status_code=status.HTTP_204_NO_CONTENT)
async def remove_review(store_id: UUID, context: UserContextDep, reviews: ReviewsDep) -> None:
    await done(reviews.remove(context, store_id))


@router.get("/me/reviews")
async def my_reviews(
    context: UserContextDep, reviews: ReviewsDep, after: PageAfter, limit: PageSize = 20
) -> dict[str, Any]:
    page = await done(reviews.by_me(context, Slice(limit, after)))
    return page_body(page, lambda named: NamedReviewOut.of(named, context.user_id))


@router.post("/reviews/{review_id}/report", status_code=status.HTTP_204_NO_CONTENT)
async def report_review(
    review_id: UUID, body: ReportIn, context: UserContextDep, reviews: ReviewsDep
) -> None:
    await done(reviews.report(context, review_id, body.reason))


@router.get("/seller/reviews")
async def received_reviews(
    context: SellerContextDep, reviews: ReviewsDep, part: SliceDep
) -> dict[str, Any]:
    page = await done(reviews.received(context, part))
    return page_body(page, lambda review: ReviewOut.of(review, context.user_id))


@router.put("/seller/reviews/{review_id}/reply", status_code=status.HTTP_204_NO_CONTENT)
async def reply_to_review(
    review_id: UUID, body: ReplyIn, context: SellerContextDep, reviews: ReviewsDep
) -> None:
    await done(reviews.reply(context, review_id, body.text))


@router.get("/admin/reviews")
async def flagged_reviews(
    context: AdminContextDep,
    reviews: ReviewsDep,
    after: PageAfter,
    hidden: bool = False,
    limit: PageSize = 20,
) -> dict[str, Any]:
    page = await done(reviews.flagged(context, hidden, Slice(limit, after)))
    return page_body(page, lambda named: NamedReviewOut.of(named, None))


def moderator(action: Moderation) -> None:
    async def handler(review_id: UUID, context: AdminContextDep, reviews: ReviewsDep) -> None:
        await done(reviews.moderate(context, review_id, action))

    handler.__name__ = f"{action.value}_review"
    router.add_api_route(
        f"/admin/reviews/{{review_id}}/{action.value}",
        handler,
        methods=["POST"],
        status_code=status.HTTP_204_NO_CONTENT,
    )


for moderation in Moderation:
    moderator(moderation)


@router.get("/seller/trade/stores/{store_id}/reviews")
async def trade_book(
    store_id: UUID, context: SellerContextDep, reviews: TradeReviewsDep
) -> TradeBookOut:
    book = await done(reviews.book(context, store_id))
    return TradeBookOut(
        average=book.average,
        count=book.count,
        can_write=book.can_write or book.mine is not None,
        mine=None if book.mine is None else TradeReviewOut.of(book.mine, context.store_id),
        items=[TradeReviewOut.of(review, context.store_id) for review in book.reviews],
    )


@router.put("/seller/trade/stores/{store_id}/review", status_code=status.HTTP_204_NO_CONTENT)
async def write_trade_review(
    store_id: UUID, body: ReviewIn, context: SellerContextDep, reviews: TradeReviewsDep
) -> None:
    await done(reviews.write(context, store_id, body.rating, body.text))


@router.delete("/seller/trade/stores/{store_id}/review", status_code=status.HTTP_204_NO_CONTENT)
async def remove_trade_review(
    store_id: UUID, context: SellerContextDep, reviews: TradeReviewsDep
) -> None:
    await done(reviews.remove(context, store_id))
