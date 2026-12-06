from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from haatly.engagement.domain.model import (
    SELLER_PICKUP_MOVES,
    InvalidEngagementError,
    PickupStatus,
    PricedOption,
    check_visit_time,
    priced_lines,
)

STORE = uuid4()
NOW = datetime(2030, 1, 10, 6, 0, tzinfo=UTC)


def option(price: int | None = 249_900, store_id: UUID = STORE) -> PricedOption:
    return PricedOption(uuid4(), uuid4(), store_id, "Ilkal saree", "Free size", price)


def test_a_visit_must_be_ahead_but_within_sixty_days() -> None:
    assert check_visit_time(NOW + timedelta(days=1), NOW) == NOW + timedelta(days=1)
    for wrong in (NOW + timedelta(minutes=5), NOW + timedelta(days=61), NOW - timedelta(days=1)):
        with pytest.raises(InvalidEngagementError):
            check_visit_time(wrong, NOW)
    with pytest.raises(InvalidEngagementError):
        check_visit_time(NOW.replace(tzinfo=None) + timedelta(days=2), NOW)


def test_a_pickup_line_uses_the_price_the_buyer_can_see() -> None:
    seen = option()
    lines = priced_lines([(seen.variant_id, 2)], {seen.variant_id: seen}, STORE)
    assert [(line.quantity, line.unit_paise) for line in lines] == [(2, 249_900)]


def test_a_hidden_price_or_another_store_cannot_be_ordered() -> None:
    hidden = option(price=None)
    elsewhere = option(store_id=uuid4())
    for wrong in (hidden, elsewhere):
        with pytest.raises(InvalidEngagementError):
            priced_lines([(wrong.variant_id, 1)], {wrong.variant_id: wrong}, STORE)


def test_a_collected_or_cancelled_pickup_is_final() -> None:
    assert PickupStatus.COLLECTED not in SELLER_PICKUP_MOVES
    assert PickupStatus.CANCELLED not in SELLER_PICKUP_MOVES
    assert PickupStatus.COLLECTED in SELLER_PICKUP_MOVES[PickupStatus.READY]
