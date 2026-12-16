from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

MAX_BULK_LINES = 50
MAX_BULK_QUANTITY = 100_000


class TradeNotFoundError(LookupError):
    pass


class NotConnectedError(PermissionError):
    pass


class AlreadyConnectedError(ValueError):
    pass


class TradeStateError(ValueError):
    pass


class InvalidTradeError(ValueError):
    def __init__(self, field_name: str) -> None:
        super().__init__(field_name)
        self.field = field_name


class ConnectionStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"


class BulkStatus(StrEnum):
    REQUESTED = "requested"
    QUOTED = "quoted"
    ACCEPTED = "accepted"
    DISPATCHED = "dispatched"
    COMPLETED = "completed"
    DECLINED = "declined"
    CANCELLED = "cancelled"


SELLER_MOVES = {
    BulkStatus.REQUESTED: {BulkStatus.QUOTED, BulkStatus.ACCEPTED, BulkStatus.DECLINED},
    BulkStatus.QUOTED: {BulkStatus.QUOTED, BulkStatus.DECLINED},
    BulkStatus.ACCEPTED: {BulkStatus.DISPATCHED, BulkStatus.COMPLETED},
    BulkStatus.DISPATCHED: {BulkStatus.COMPLETED},
}
BUYER_MOVES = {
    BulkStatus.REQUESTED: {BulkStatus.CANCELLED},
    BulkStatus.QUOTED: {BulkStatus.ACCEPTED, BulkStatus.CANCELLED},
}


@dataclass(frozen=True)
class Partner:
    id: UUID
    name: str
    slug: str
    kinds: tuple[str, ...]
    city: str
    is_live: bool


@dataclass(frozen=True)
class Connection:
    id: UUID
    from_store_id: UUID
    to_store_id: UUID
    status: ConnectionStatus
    note: str
    created_at: datetime
    other_name: str = ""
    other_slug: str = ""

    def other(self, mine: UUID) -> UUID:
        return self.to_store_id if self.from_store_id == mine else self.from_store_id


@dataclass(frozen=True)
class Message:
    id: UUID
    store_id: UUID
    body: str
    created_at: datetime


@dataclass(frozen=True)
class Enquiry:
    id: UUID
    from_store_id: UUID
    to_store_id: UUID
    subject: str
    created_at: datetime
    updated_at: datetime
    other_name: str = ""
    messages: tuple[Message, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Terms:
    variant_id: UUID
    store_id: UUID
    product_id: UUID
    title: str
    label: str
    price_paise: int
    min_quantity: int


@dataclass(frozen=True)
class BulkLine:
    line_no: int
    variant_id: UUID
    title: str
    label: str
    quantity: int
    unit_paise: int


@dataclass(frozen=True)
class BulkOrder:
    id: UUID
    buyer_store_id: UUID
    seller_store_id: UUID
    status: BulkStatus
    total_paise: int
    note: str
    reply: str
    created_at: datetime
    updated_at: datetime
    lines: tuple[BulkLine, ...] = field(default_factory=tuple)
    other_name: str = ""

    @property
    def code(self) -> str:
        return self.id.hex[:6].upper()


def priced_bulk(
    wanted: list[tuple[UUID, int]], terms: dict[UUID, Terms], seller_store_id: UUID
) -> tuple[BulkLine, ...]:
    chosen = [(variant_id, quantity) for variant_id, quantity in wanted if quantity > 0]
    if not 1 <= len(chosen) <= MAX_BULK_LINES:
        raise InvalidTradeError("lines")
    lines = []
    for number, (variant_id, quantity) in enumerate(chosen, start=1):
        found = terms.get(variant_id)
        if found is None or found.store_id != seller_store_id:
            raise InvalidTradeError("option")
        if not found.min_quantity <= quantity <= MAX_BULK_QUANTITY:
            raise InvalidTradeError("minimum")
        lines.append(
            BulkLine(number, variant_id, found.title, found.label, quantity, found.price_paise)
        )
    return tuple(lines)
