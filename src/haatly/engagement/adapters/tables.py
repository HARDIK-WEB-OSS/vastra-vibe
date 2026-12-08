from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID

from haatly.catalog.public import catalog_metadata
from haatly.identity.public import identity_metadata
from haatly.platform.public import module_metadata
from haatly.stores.public import stores_metadata

SCHEMA = "engagement"
metadata = module_metadata(SCHEMA)
users = identity_metadata.tables["identity.users"]
stores = stores_metadata.tables["stores.stores"]
variants = catalog_metadata.tables["catalog.variants"]


def moment(name: str) -> Column[datetime]:
    return Column(name, DateTime(timezone=True), nullable=False)


def owner_columns() -> list[Column[Any]]:
    return [
        Column("store_id", UUID(as_uuid=True), ForeignKey(stores.c.id), nullable=False),
        Column("user_id", UUID(as_uuid=True), ForeignKey(users.c.id), nullable=False),
    ]


def indexes(table: str) -> list[Index]:
    return [
        Index(f"ix_{table}_store_created", "store_id", "created_at"),
        Index(f"ix_{table}_user_created", "user_id", "created_at"),
    ]


product_requests = Table(
    "product_requests",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    *owner_columns(),
    Column("what", Text, nullable=False),
    Column("details", Text, nullable=False, server_default=""),
    Column("size", Text, nullable=False, server_default=""),
    Column("colour", Text, nullable=False, server_default=""),
    Column("quantity", Integer, nullable=False),
    Column("budget_paise", BigInteger, nullable=True),
    Column("status", Text, nullable=False),
    Column("reply_kind", Text, nullable=True),
    Column("reply_text", Text, nullable=False, server_default=""),
    Column("quote_paise", BigInteger, nullable=True),
    moment("created_at"),
    moment("updated_at"),
    *indexes("product_requests"),
)

visits = Table(
    "visits",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    *owner_columns(),
    moment("starts_at"),
    Column("party_size", SmallInteger, nullable=False),
    Column("note", Text, nullable=False, server_default=""),
    Column("status", Text, nullable=False),
    Column("reply", Text, nullable=False, server_default=""),
    moment("created_at"),
    moment("updated_at"),
    *indexes("visits"),
)

pickup_orders = Table(
    "pickup_orders",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    *owner_columns(),
    Column("status", Text, nullable=False),
    Column("total_paise", BigInteger, nullable=False),
    Column("note", Text, nullable=False, server_default=""),
    Column("reply", Text, nullable=False, server_default=""),
    Column("cancelled_by", Text, nullable=True),
    moment("created_at"),
    moment("updated_at"),
    UniqueConstraint("store_id", "id", name="uq_pickup_orders_store_id"),
    *indexes("pickup_orders"),
)

pickup_lines = Table(
    "pickup_lines",
    metadata,
    Column("order_id", UUID(as_uuid=True), primary_key=True),
    Column("line_no", SmallInteger, primary_key=True),
    *owner_columns(),
    Column("variant_id", UUID(as_uuid=True), nullable=False),
    Column("product_id", UUID(as_uuid=True), nullable=False),
    Column("title", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("unit_paise", BigInteger, nullable=False),
    ForeignKeyConstraint(
        ["store_id", "order_id"],
        [pickup_orders.c.store_id, pickup_orders.c.id],
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(["store_id", "variant_id"], [variants.c.store_id, variants.c.id]),
)
