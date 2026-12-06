from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "stores"
KINDS = "ARRAY['wholesaler', 'retailer', 'manufacturer']::text[]"
PROFILE_COLUMNS = (
    "kinds",
    "address_line",
    "city",
    "phone",
    "opening_hours",
    "benefits",
    "min_order_note",
)
DIRECTORY = """
CREATE OR REPLACE VIEW stores.directory WITH (security_invoker = true) AS
SELECT id, name, slug, description, price_visibility, kinds, city
FROM stores.stores
WHERE status = 'active' AND is_published
"""
DETACHED_DIRECTORY = """
CREATE OR REPLACE VIEW stores.directory WITH (security_invoker = true) AS
SELECT id, name, slug, description, price_visibility,
       ARRAY['retailer']::text[] AS kinds, ''::text AS city
FROM stores.stores
WHERE status = 'active' AND is_published
"""
STORE_PHOTOS_READABLE = "product_id IS NULL AND status = 'ready' AND stores.is_live(store_id)"


def text_column(name: str) -> sa.Column[str]:
    return sa.Column(name, sa.Text(), nullable=False, server_default="")


def add_profile() -> None:
    op.add_column(
        "stores",
        sa.Column(
            "kinds",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("ARRAY['retailer']::text[]"),
        ),
        schema=SCHEMA,
    )
    for name in ("address_line", "city", "phone", "opening_hours", "min_order_note"):
        op.add_column("stores", text_column(name), schema=SCHEMA)
    op.add_column(
        "stores",
        sa.Column(
            "benefits",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("ARRAY[]::text[]"),
        ),
        schema=SCHEMA,
    )
    checks = {
        "kinds_known": f"cardinality(kinds) BETWEEN 1 AND 3 AND kinds <@ {KINDS}",
        "phone_valid": "phone = '' OR phone ~ '^[6-9][0-9]{9}$'",
        "benefits_bounded": "cardinality(benefits) <= 8",
        "address_bounded": "char_length(address_line) <= 300 AND char_length(city) <= 80",
        "notes_bounded": (
            "char_length(opening_hours) <= 200 AND char_length(min_order_note) <= 300"
        ),
    }
    for name, condition in checks.items():
        op.create_check_constraint(op.f(f"ck_stores_{name}"), "stores", condition, schema=SCHEMA)
    op.execute(f"GRANT UPDATE ({', '.join(PROFILE_COLUMNS)}) ON stores.stores TO haatly_app")
    op.execute(DIRECTORY)


def allow_store_photos() -> None:
    op.alter_column("product_images", "product_id", nullable=True, schema="catalog")
    op.create_index(
        "ix_product_images_store_photos",
        "product_images",
        ["store_id", "position"],
        schema="catalog",
        postgresql_where=sa.text("product_id IS NULL"),
    )
    op.execute(
        "CREATE POLICY product_images_store_photo ON catalog.product_images FOR SELECT "
        f"USING ({STORE_PHOTOS_READABLE})"
    )


def upgrade() -> None:
    add_profile()
    allow_store_photos()


def downgrade() -> None:
    op.execute("DROP POLICY product_images_store_photo ON catalog.product_images")
    op.drop_index("ix_product_images_store_photos", "product_images", schema="catalog")
    op.execute("DELETE FROM catalog.product_images WHERE product_id IS NULL")
    op.alter_column("product_images", "product_id", nullable=False, schema="catalog")
    op.execute(DETACHED_DIRECTORY)
    for name in PROFILE_COLUMNS:
        op.drop_column("stores", name, schema=SCHEMA)
