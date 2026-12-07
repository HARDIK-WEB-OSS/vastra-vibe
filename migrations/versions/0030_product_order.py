from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNTIME_ROLES = "haatly_app, haatly_ops"
STOREFRONT_PRODUCTS = """
CREATE OR REPLACE VIEW catalog.storefront_products WITH (security_invoker = true) AS
SELECT id AS product_id, store_id, title, description, visibility, search, created_at,
    category, fabric, sort_order
FROM catalog.products
WHERE status = 'active'
"""
OLD_STOREFRONT_PRODUCTS = """
CREATE VIEW catalog.storefront_products WITH (security_invoker = true) AS
SELECT id AS product_id, store_id, title, description, visibility, search, created_at,
    category, fabric
FROM catalog.products
WHERE status = 'active'
"""


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        schema="catalog",
    )
    op.create_check_constraint(
        op.f("ck_products_sort_order_not_negative"),
        "products",
        "sort_order >= 0",
        schema="catalog",
    )
    op.execute("GRANT UPDATE (sort_order) ON catalog.products TO haatly_app")
    op.execute(STOREFRONT_PRODUCTS)


def downgrade() -> None:
    op.execute("DROP VIEW catalog.storefront_products")
    op.execute(OLD_STOREFRONT_PRODUCTS)
    op.execute(f"GRANT SELECT ON catalog.storefront_products TO {RUNTIME_ROLES}")
    op.execute("REVOKE UPDATE (sort_order) ON catalog.products FROM haatly_app")
    op.drop_constraint(
        op.f("ck_products_sort_order_not_negative"), "products", schema="catalog", type_="check"
    )
    op.drop_column("products", "sort_order", schema="catalog")
