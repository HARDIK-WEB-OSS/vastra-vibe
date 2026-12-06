from collections.abc import Sequence

from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OVERVIEW = """
CREATE FUNCTION platform.admin_overview() RETURNS TABLE (metric text, amount bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
BEGIN
    IF caller IS DISTINCT FROM 'admin' THEN
        RAISE EXCEPTION 'admins only' USING ERRCODE = 'insufficient_privilege';
    END IF;
    PERFORM set_config('app.role', 'system', true);
    RETURN QUERY
    SELECT 'users', count(*) FROM identity.users WHERE deleted_at IS NULL
    UNION ALL SELECT 'stores_' || status, count(*) FROM stores.stores GROUP BY status
    UNION ALL SELECT 'stores_published', count(*) FROM stores.stores
        WHERE status = 'active' AND is_published
    UNION ALL SELECT 'members', count(*) FROM membership.memberships WHERE status = 'active'
    UNION ALL SELECT 'join_requests', count(*) FROM membership.memberships
        WHERE status = 'pending'
    UNION ALL SELECT 'products', count(*) FROM catalog.products WHERE status = 'active'
    UNION ALL SELECT 'requests_open', count(*) FROM engagement.product_requests
        WHERE status = 'open'
    UNION ALL SELECT 'visits_upcoming', count(*) FROM engagement.visits
        WHERE status IN ('requested', 'confirmed', 'rescheduled') AND starts_at > now()
    UNION ALL SELECT 'pickups_open', count(*) FROM engagement.pickup_orders
        WHERE status IN ('placed', 'accepted', 'ready')
    UNION ALL SELECT 'pickups_collected', count(*) FROM engagement.pickup_orders
        WHERE status = 'collected'
    UNION ALL SELECT 'connections', count(*) FROM trade.connections WHERE status = 'accepted'
    UNION ALL SELECT 'bulk_orders_open', count(*) FROM trade.bulk_orders
        WHERE status IN ('requested', 'quoted', 'accepted', 'dispatched');
    PERFORM set_config('app.role', caller, true);
END
$$
"""


def upgrade() -> None:
    op.execute(OVERVIEW)
    op.execute("REVOKE EXECUTE ON FUNCTION platform.admin_overview() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.admin_overview() TO haatly_app, haatly_ops")


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.admin_overview()")
