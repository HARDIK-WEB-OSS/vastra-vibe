from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

MAX_REVIEW_LENGTH = 1000
MAX_REASON_LENGTH = 300
LOWEST_RATING = 1
HIGHEST_RATING = 5


class Evidence(StrEnum):
    PICKUP = "pickup"
    VISIT = "visit"
    ORDER = "order"


class Moderation(StrEnum):
    HIDE = "hide"
    RESTORE = "restore"
    DISMISS = "dismiss"


class InvalidReviewError(ValueError):
    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


class ReviewNotFoundError(LookupError):
    pass


class NotVerifiedError(PermissionError):
    pass


class ReviewHiddenError(ValueError):
    pass


def checked_rating(rating: int) -> int:
    if isinstance(rating, bool) or not LOWEST_RATING <= rating <= HIGHEST_RATING:
        raise InvalidReviewError("rating")
    return rating


def checked_text(value: str, field: str = "text", limit: int = MAX_REVIEW_LENGTH) -> str:
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not 1 <= len(cleaned) <= limit:
        raise InvalidReviewError(field)
    return cleaned


@dataclass(frozen=True)
class Entry:
    rating: int
    body: str

    @classmethod
    def of(cls, rating: int, body: str) -> "Entry":
        return cls(checked_rating(rating), checked_text(body))


@dataclass(frozen=True)
class StoreReview:
    id: UUID
    store_id: UUID
    user_id: UUID
    entry: Entry
    verified_by: Evidence
    created_at: datetime
    updated_at: datetime
    reply: str | None = None
    replied_at: datetime | None = None
    hidden_at: datetime | None = None

    @property
    def edited(self) -> bool:
        return self.updated_at > self.created_at

    @property
    def hidden(self) -> bool:
        return self.hidden_at is not None


@dataclass(frozen=True)
class Report:
    id: UUID
    review_id: UUID
    user_id: UUID
    reason: str
    created_at: datetime


@dataclass(frozen=True)
class ShopLabel:
    name: str
    slug: str


@dataclass(frozen=True)
class NamedReview:
    review: StoreReview
    shop: ShopLabel | None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class Standing:
    mine: StoreReview | None
    evidence: Evidence | None

    @property
    def can_write(self) -> bool:
        if self.mine is not None:
            return not self.mine.hidden
        return self.evidence is not None


@dataclass(frozen=True)
class StoreRating:
    store_id: UUID
    average: float | None
    count: int
    members_only: bool


@dataclass(frozen=True)
class TradeReview:
    id: UUID
    from_store_id: UUID
    to_store_id: UUID
    entry: Entry
    created_at: datetime
    updated_at: datetime
    author: str = ""

    @property
    def edited(self) -> bool:
        return self.updated_at > self.created_at


@dataclass(frozen=True)
class TradeBook:
    average: float | None
    count: int
    reviews: tuple[TradeReview, ...]
    mine: TradeReview | None
    can_write: bool
