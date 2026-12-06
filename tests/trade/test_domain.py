from uuid import UUID, uuid4

import pytest

from haatly.trade.domain.model import (
    BUYER_MOVES,
    SELLER_MOVES,
    BulkStatus,
    InvalidTradeError,
    Terms,
    priced_bulk,
)

SELLER = uuid4()


def terms(min_quantity: int = 10, store_id: UUID = SELLER) -> Terms:
    return Terms(uuid4(), store_id, uuid4(), "Georgette saree", "Free size", 180_000, min_quantity)


def test_a_bulk_line_is_priced_at_the_wholesale_price() -> None:
    offered = terms()
    lines = priced_bulk([(offered.variant_id, 20)], {offered.variant_id: offered}, SELLER)
    assert [(line.quantity, line.unit_paise, line.title) for line in lines] == [
        (20, 180_000, "Georgette saree")
    ]


def test_a_line_below_the_minimum_is_refused() -> None:
    offered = terms(min_quantity=10)
    with pytest.raises(InvalidTradeError):
        priced_bulk([(offered.variant_id, 5)], {offered.variant_id: offered}, SELLER)


def test_zero_quantities_are_skipped_but_an_empty_order_is_refused() -> None:
    offered = terms()
    with pytest.raises(InvalidTradeError):
        priced_bulk([(offered.variant_id, 0)], {offered.variant_id: offered}, SELLER)


def test_an_option_not_offered_by_that_seller_is_refused() -> None:
    other = terms(store_id=uuid4())
    with pytest.raises(InvalidTradeError):
        priced_bulk([(other.variant_id, 20)], {other.variant_id: other}, SELLER)
    with pytest.raises(InvalidTradeError):
        priced_bulk([(uuid4(), 20)], {}, SELLER)


def test_only_the_buyer_accepts_a_quote_and_finished_orders_do_not_move() -> None:
    assert BulkStatus.ACCEPTED in BUYER_MOVES[BulkStatus.QUOTED]
    assert BulkStatus.ACCEPTED not in SELLER_MOVES[BulkStatus.QUOTED]
    for done in (BulkStatus.COMPLETED, BulkStatus.CANCELLED, BulkStatus.DECLINED):
        assert done not in SELLER_MOVES
        assert done not in BUYER_MOVES
