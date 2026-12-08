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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from haatly.catalog.public import catalog_metadata
from haatly.platform.public import module_metadata
from haatly.stores.public import stores_metadata

SCHEMA = "trade"
metadata = module_metadata(SCHEMA)
stores = stores_metadata.tables["stores.stores"]
variants = catalog_metadata.tables["catalog.variants"]


def store_column(name: str) -> Column[Any]:
    return Column(name, UUID(as_uuid=True), ForeignKey(stores.c.id), nullable=False)


def moment(name: str) -> Column[Any]:
    return Column(name, DateTime(timezone=True), nullable=False)


connections = Table(
    "connections",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    store_column("from_store_id"),
    store_column("to_store_id"),
    Column("status", Text, nullable=False),
    Column("note", Text, nullable=False, server_default=""),
    moment("created_at"),
    moment("updated_at"),
    Index("ix_connections_to_store", "to_store_id"),
    Index(
        "uq_connections_pair",
        func.least(text("from_store_id"), text("to_store_id")),
        func.greatest(text("from_store_id"), text("to_store_id")),
        unique=True,
    ),
)

enquiries = Table(
    "enquiries",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    store_column("from_store_id"),
    store_column("to_store_id"),
    Column("subject", Text, nullable=False),
    moment("created_at"),
    moment("updated_at"),
    Index("ix_enquiries_from_store_id", "from_store_id", "updated_at"),
    Index("ix_enquiries_to_store_id", "to_store_id", "updated_at"),
)

enquiry_messages = Table(
    "enquiry_messages",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "enquiry_id",
        UUID(as_uuid=True),
        ForeignKey(enquiries.c.id, ondelete="CASCADE"),
        nullable=False,
    ),
    store_column("store_id"),
    Column("body", Text, nullable=False),
    moment("created_at"),
    Index("ix_enquiry_messages_enquiry", "enquiry_id", "created_at"),
)

wholesale_terms = Table(
    "wholesale_terms",
    metadata,
    Column("variant_id", UUID(as_uuid=True), primary_key=True),
    Column("store_id", UUID(as_uuid=True), nullable=False),
    Column("product_id", UUID(as_uuid=True), nullable=False),
    Column("title", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("price_paise", BigInteger, nullable=False),
    Column("min_quantity", Integer, nullable=False),
    moment("updated_at"),
    ForeignKeyConstraint(
        ["store_id", "variant_id"], [variants.c.store_id, variants.c.id], ondelete="CASCADE"
    ),
    Index("ix_wholesale_terms_store", "store_id"),
)

bulk_orders = Table(
    "bulk_orders",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    store_column("buyer_store_id"),
    store_column("seller_store_id"),
    Column("status", Text, nullable=False),
    Column("total_paise", BigInteger, nullable=False),
    Column("note", Text, nullable=False, server_default=""),
    Column("reply", Text, nullable=False, server_default=""),
    moment("created_at"),
    moment("updated_at"),
    Index("ix_bulk_orders_buyer_store_id", "buyer_store_id", "created_at"),
    Index("ix_bulk_orders_seller_store_id", "seller_store_id", "created_at"),
)

bulk_lines = Table(
    "bulk_lines",
    metadata,
    Column(
        "order_id",
        UUID(as_uuid=True),
        ForeignKey(bulk_orders.c.id, ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("line_no", SmallInteger, primary_key=True),
    Column("buyer_store_id", UUID(as_uuid=True), nullable=False),
    Column("seller_store_id", UUID(as_uuid=True), nullable=False),
    Column("variant_id", UUID(as_uuid=True), nullable=False),
    Column("title", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("unit_paise", BigInteger, nullable=False),
)
