import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

SLUG_SHAPE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,48}[a-z0-9])$")


class InvalidSlugError(ValueError):
    pass


def check_slug(raw: str) -> str:
    slug = raw.strip().lower()
    if not SLUG_SHAPE.fullmatch(slug):
        raise InvalidSlugError
    return slug


class StoreStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"


class StoreKind(StrEnum):
    WHOLESALER = "wholesaler"
    RETAILER = "retailer"
    MANUFACTURER = "manufacturer"


MAX_BENEFITS = 8


class PriceVisibility(StrEnum):
    PUBLIC = "public"
    MEMBERS = "members"


@dataclass(frozen=True)
class Store:
    id: UUID
    owner_user_id: UUID
    name: str
    slug: str
    description: str
    status: StoreStatus
    is_published: bool
    price_visibility: PriceVisibility
    created_at: datetime
    platform_fee_bps: int = 0
    kinds: tuple[StoreKind, ...] = (StoreKind.RETAILER,)
    address_line: str = ""
    city: str = ""
    phone: str = ""
    opening_hours: str = ""
    benefits: tuple[str, ...] = ()
    min_order_note: str = ""

    @property
    def is_live(self) -> bool:
        return self.status is StoreStatus.ACTIVE and self.is_published


@dataclass(frozen=True)
class StoreChanges:
    name: str | None = None
    description: str | None = None
    is_published: bool | None = None
    price_visibility: PriceVisibility | None = None
    kinds: tuple[StoreKind, ...] | None = None
    address_line: str | None = None
    city: str | None = None
    phone: str | None = None
    opening_hours: str | None = None
    benefits: tuple[str, ...] | None = None
    min_order_note: str | None = None

    def values(self) -> dict[str, object]:
        found: dict[str, object] = {}
        for key, value in vars(self).items():
            if value is None:
                continue
            if key == "kinds":
                found[key] = sorted({kind.value for kind in value})
            elif key == "benefits":
                found[key] = list(value)
            else:
                found[key] = value
        return found
