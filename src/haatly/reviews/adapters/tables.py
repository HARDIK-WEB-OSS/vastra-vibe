from datetime import datetime
from typing import Any

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from haatly.identity.public import identity_metadata
from haatly.platform.public import module_metadata
from haatly.stores.public import stores_metadata

SCHEMA = "reviews"
metadata = module_metadata(SCHEMA)
users = identity_metadata.tables["identity.users"]
stores = stores_metadata.tables["stores.stores"]


def moment(name: str, nullable: bool = False) -> Column[datetime]:
    return Column(name, DateTime(timezone=True), nullable=nullable)


def link(name: str, target: Column[Any], ondelete: str | None = None) -> Column[Any]:
    return Column(name, UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), nullable=False)


def entry_columns() -> list[Column[Any]]:
    return [
        Column("rating", SmallInteger, nullable=False),
        Column("body", Text, nullable=False),
        moment("created_at"),
        moment("updated_at"),
    ]


store_reviews = Table(
    "store_reviews",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    link("store_id", stores.c.id),
    link("user_id", users.c.id),
    *entry_columns(),
    Column("verified_by", Text, nullable=False),
    Column("reply", Text, nullable=True),
    moment("replied_at", nullable=True),
    moment("hidden_at", nullable=True),
    UniqueConstraint("store_id", "user_id", name="uq_store_reviews_store_id_user_id"),
    Index("ix_store_reviews_store", "store_id", "created_at", "id"),
    Index("ix_store_reviews_user", "user_id"),
)

review_reports = Table(
    "review_reports",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    link("review_id", store_reviews.c.id, ondelete="CASCADE"),
    link("user_id", users.c.id),
    Column("reason", Text, nullable=False),
    moment("created_at"),
    moment("resolved_at", nullable=True),
    UniqueConstraint("review_id", "user_id", name="uq_review_reports_review_id_user_id"),
    Index("ix_review_reports_waiting", "review_id", postgresql_where=text("resolved_at IS NULL")),
)

trade_reviews = Table(
    "trade_reviews",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    link("from_store_id", stores.c.id),
    link("to_store_id", stores.c.id),
    *entry_columns(),
    UniqueConstraint(
        "from_store_id", "to_store_id", name="uq_trade_reviews_from_store_id_to_store_id"
    ),
    Index("ix_trade_reviews_to_store", "to_store_id", "created_at"),
)
