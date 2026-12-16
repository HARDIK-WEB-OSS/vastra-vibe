from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from haatly.reviews.domain.model import (
    Entry,
    Evidence,
    InvalidReviewError,
    Standing,
    StoreReview,
    checked_text,
)

NOW = datetime(2026, 12, 15, tzinfo=UTC)


def review(hidden: bool = False, edited: bool = False) -> StoreReview:
    return StoreReview(
        uuid4(),
        uuid4(),
        uuid4(),
        Entry.of(4, "Good cloth"),
        Evidence.PICKUP,
        NOW,
        NOW + timedelta(hours=1) if edited else NOW,
        hidden_at=NOW if hidden else None,
    )


@pytest.mark.parametrize("rating", [0, 6, -1, True])
def test_a_rating_is_one_to_five(rating: int) -> None:
    with pytest.raises(InvalidReviewError, match="rating"):
        Entry.of(rating, "Good cloth")


def test_text_is_trimmed_and_limited_to_a_thousand_characters() -> None:
    assert Entry.of(5, "  fine \r\n cloth ").body == "fine \n cloth"
    assert len(checked_text("a" * 998 + "\r\n" + "b")) == 1000
    for body in ("", "   ", "a" * 1001):
        with pytest.raises(InvalidReviewError, match="text"):
            Entry.of(5, body)


def test_only_a_verified_visitor_or_the_author_of_a_shown_review_may_write() -> None:
    assert not Standing(None, None).can_write
    assert Standing(None, Evidence.VISIT).can_write
    assert Standing(review(), None).can_write
    assert not Standing(review(hidden=True), Evidence.PICKUP).can_write


def test_a_changed_review_is_marked_as_edited() -> None:
    assert not review().edited
    assert review(edited=True).edited
