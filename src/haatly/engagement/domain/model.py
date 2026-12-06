from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

MAX_PICKUP_LINES = 20
MAX_PICKUP_QUANTITY = 100
MAX_REQUEST_QUANTITY = 1000
VISIT_HORIZON = timedelta(days=60)
VISIT_LEAD = timedelta(minutes=30)


class EngagementNotFoundError(LookupError):
    pass


class NotMemberError(PermissionError):
    pass


class TransitionError(ValueError):
    pass


class InvalidEngagementError(ValueError):
    def __init__(self, field_name: str) -> None:
        super().__init__(field_name)
        self.field = field_name


class RequestStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    CLOSED = "closed"
    WITHDRAWN = "withdrawn"


class ReplyKind(StrEnum):
    QUOTE = "quote"
    ALTERNATIVE = "alternative"
    VISIT = "visit"
    UNAVAILABLE = "unavailable"
    MESSAGE = "message"


class VisitStatus(StrEnum):
    REQUESTED = "requested"
    CONFIRMED = "confirmed"
    RESCHEDULED = "rescheduled"
    DECLINED = "declined"
    CANCELLED = "cancelled"


class PickupStatus(StrEnum):
    PLACED = "placed"
    ACCEPTED = "accepted"
    READY = "ready"
    COLLECTED = "collected"
    CANCELLED = "cancelled"


SELLER_VISIT_MOVES = {
    VisitStatus.REQUESTED: {VisitStatus.CONFIRMED, VisitStatus.DECLINED, VisitStatus.RESCHEDULED},
    VisitStatus.RESCHEDULED: {VisitStatus.RESCHEDULED, VisitStatus.DECLINED},
    VisitStatus.CONFIRMED: {VisitStatus.DECLINED, VisitStatus.RESCHEDULED},
}
SELLER_PICKUP_MOVES = {
    PickupStatus.PLACED: {PickupStatus.ACCEPTED, PickupStatus.CANCELLED},
    PickupStatus.ACCEPTED: {PickupStatus.READY, PickupStatus.CANCELLED},
    PickupStatus.READY: {PickupStatus.COLLECTED, PickupStatus.CANCELLED},
}


@dataclass(frozen=True)
class RequestDraft:
    what: str
    details: str = ""
    size: str = ""
    colour: str = ""
    quantity: int = 1
    budget_paise: int | None = None

    def checked(self) -> "RequestDraft":
        if not 1 <= len(self.what) <= 200:
            raise InvalidEngagementError("what")
        if not 1 <= self.quantity <= MAX_REQUEST_QUANTITY:
            raise InvalidEngagementError("quantity")
        if self.budget_paise is not None and self.budget_paise < 0:
            raise InvalidEngagementError("budget")
        return self


@dataclass(frozen=True)
class ProductRequest:
    id: UUID
    store_id: UUID
    user_id: UUID
    what: str
    details: str
    size: str
    colour: str
    quantity: int
    budget_paise: int | None
    status: RequestStatus
    reply_kind: ReplyKind | None
    reply_text: str
    quote_paise: int | None
    created_at: datetime
    updated_at: datetime
    store_name: str = ""


@dataclass(frozen=True)
class Visit:
    id: UUID
    store_id: UUID
    user_id: UUID
    starts_at: datetime
    party_size: int
    note: str
    status: VisitStatus
    reply: str
    created_at: datetime
    updated_at: datetime
    store_name: str = ""


@dataclass(frozen=True)
class PricedOption:
    variant_id: UUID
    product_id: UUID
    store_id: UUID
    title: str
    label: str
    price_paise: int | None


@dataclass(frozen=True)
class PickupLine:
    line_no: int
    variant_id: UUID
    product_id: UUID
    title: str
    label: str
    quantity: int
    unit_paise: int

    @property
    def total_paise(self) -> int:
        return self.quantity * self.unit_paise


@dataclass(frozen=True)
class PickupOrder:
    id: UUID
    store_id: UUID
    user_id: UUID
    status: PickupStatus
    total_paise: int
    note: str
    reply: str
    cancelled_by: str | None
    created_at: datetime
    updated_at: datetime
    lines: tuple[PickupLine, ...] = field(default_factory=tuple)
    store_name: str = ""

    @property
    def code(self) -> str:
        return self.id.hex[:6].upper()


def check_visit_time(starts_at: datetime, now: datetime) -> datetime:
    if starts_at.tzinfo is None:
        raise InvalidEngagementError("time")
    if starts_at < now + VISIT_LEAD or starts_at > now + VISIT_HORIZON:
        raise InvalidEngagementError("time")
    return starts_at


def priced_lines(
    wanted: list[tuple[UUID, int]], options: dict[UUID, PricedOption], store_id: UUID
) -> tuple[PickupLine, ...]:
    if not 1 <= len(wanted) <= MAX_PICKUP_LINES:
        raise InvalidEngagementError("lines")
    lines = []
    for number, (variant_id, quantity) in enumerate(wanted, start=1):
        option = options.get(variant_id)
        if option is None or option.store_id != store_id or option.price_paise is None:
            raise InvalidEngagementError("option")
        if not 1 <= quantity <= MAX_PICKUP_QUANTITY:
            raise InvalidEngagementError("quantity")
        lines.append(
            PickupLine(
                number,
                variant_id,
                option.product_id,
                option.title,
                option.label,
                quantity,
                option.price_paise,
            )
        )
    return tuple(lines)
