from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNTIME_ROLES = "haatly_app, haatly_ops"
SYSTEM = "platform.actor_role() = 'system'"
MINE = "user_id = platform.actor_user_id()"
SELLER = "store_id = platform.actor_store_id() AND platform.actor_role() = 'seller'"
MEMBER_OF_LIVE_STORE = (
    "store_id IN (SELECT mine.store_id FROM membership.my_active_memberships AS mine) "
    "AND stores.is_live(store_id)"
)
TABLES = ("product_requests", "visits", "pickup_orders", "pickup_lines")

PUSH = """
CREATE FUNCTION notifications.push(
    recipient uuid, kind text, title text, body text, link text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
BEGIN
    IF recipient IS NULL THEN
        RETURN;
    END IF;
    PERFORM set_config('app.role', 'system', true);
    INSERT INTO notifications.notifications (user_id, kind, title, body, link)
    VALUES (recipient, kind, left(title, 200), left(body, 500), link);
    PERFORM set_config('app.role', coalesce(caller, ''), true);
END
$$
"""

STORE_NAME = """
CREATE FUNCTION notifications.store_name(target uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
    answer text;
BEGIN
    PERFORM set_config('app.role', 'system', true);
    SELECT name INTO answer FROM stores.stores WHERE id = target;
    PERFORM set_config('app.role', coalesce(caller, ''), true);
    RETURN coalesce(answer, 'A store');
END
$$
"""

REQUEST_EVENTS = """
CREATE FUNCTION engagement.request_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'request.new',
            'New product request', NEW.what, '/seller/requests');
    ELSIF NEW.status = 'answered' AND NEW.updated_at IS DISTINCT FROM OLD.updated_at THEN
        PERFORM notifications.push(NEW.user_id, 'request.answered',
            notifications.store_name(NEW.store_id) || ' answered your request', NEW.what,
            '/account/requests');
    ELSIF NEW.status = 'closed' AND OLD.status <> 'closed' THEN
        PERFORM notifications.push(NEW.user_id, 'request.closed',
            notifications.store_name(NEW.store_id) || ' closed your request', NEW.what,
            '/account/requests');
    END IF;
    RETURN NEW;
END
$$
"""

REQUEST_GUARD = """
CREATE FUNCTION engagement.guard_request() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    role text := platform.actor_role();
BEGIN
    IF role = 'system' THEN
        RETURN NEW;
    END IF;
    IF NEW.store_id <> OLD.store_id OR NEW.user_id <> OLD.user_id OR NEW.what <> OLD.what THEN
        RAISE EXCEPTION 'request identity is fixed' USING ERRCODE = 'check_violation';
    END IF;
    IF role = 'seller' THEN
        IF OLD.status IN ('withdrawn', 'closed') OR NEW.status NOT IN ('answered', 'closed') THEN
            RAISE EXCEPTION 'request cannot move from % to %', OLD.status, NEW.status
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status NOT IN ('open', 'answered') OR NEW.status <> 'withdrawn'
        OR NEW.reply_kind IS DISTINCT FROM OLD.reply_kind
        OR NEW.reply_text IS DISTINCT FROM OLD.reply_text
        OR NEW.quote_paise IS DISTINCT FROM OLD.quote_paise THEN
        RAISE EXCEPTION 'a buyer can only withdraw an open request'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

VISIT_EVENTS = """
CREATE FUNCTION engagement.visit_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    shop text := notifications.store_name(NEW.store_id);
    day text := to_char(NEW.starts_at AT TIME ZONE 'Asia/Kolkata', 'DD Mon, HH12:MI AM');
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'visit.new',
            'Visit request for ' || day, NEW.note, '/seller/visits');
    ELSIF NEW.status = OLD.status AND NEW.starts_at = OLD.starts_at THEN
        RETURN NEW;
    ELSIF NEW.status = 'confirmed' AND OLD.status = 'rescheduled' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'visit.accepted',
            'Visit on ' || day || ' accepted', NEW.note, '/seller/visits');
    ELSIF NEW.status = 'confirmed' THEN
        PERFORM notifications.push(NEW.user_id, 'visit.confirmed',
            shop || ' confirmed your visit on ' || day, NEW.reply, '/account/visits');
    ELSIF NEW.status = 'rescheduled' THEN
        PERFORM notifications.push(NEW.user_id, 'visit.rescheduled',
            shop || ' suggested ' || day || ' for your visit', NEW.reply, '/account/visits');
    ELSIF NEW.status = 'declined' THEN
        PERFORM notifications.push(NEW.user_id, 'visit.declined',
            shop || ' cannot take your visit on ' || day, NEW.reply, '/account/visits');
    ELSIF NEW.status = 'cancelled' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'visit.cancelled',
            'Visit on ' || day || ' cancelled by the buyer', NEW.note, '/seller/visits');
    END IF;
    RETURN NEW;
END
$$
"""

VISIT_GUARD = """
CREATE FUNCTION engagement.guard_visit() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    role text := platform.actor_role();
    allowed boolean;
BEGIN
    IF role = 'system' THEN
        RETURN NEW;
    END IF;
    IF NEW.store_id <> OLD.store_id OR NEW.user_id <> OLD.user_id THEN
        RAISE EXCEPTION 'visit identity is fixed' USING ERRCODE = 'check_violation';
    END IF;
    IF role = 'seller' THEN
        allowed := (OLD.status, NEW.status) IN (
            ('requested', 'confirmed'), ('requested', 'declined'), ('requested', 'rescheduled'),
            ('rescheduled', 'rescheduled'), ('rescheduled', 'declined'),
            ('confirmed', 'declined'), ('confirmed', 'rescheduled')
        );
    ELSE
        allowed := NEW.reply IS NOT DISTINCT FROM OLD.reply AND (
            ((OLD.status, NEW.status) IN (
                ('requested', 'cancelled'), ('rescheduled', 'cancelled'), ('confirmed', 'cancelled')
            ) AND NEW.starts_at = OLD.starts_at)
            OR ((OLD.status, NEW.status) = ('rescheduled', 'confirmed')
                AND NEW.starts_at = OLD.starts_at)
        );
    END IF;
    IF NOT allowed THEN
        RAISE EXCEPTION 'visit cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

ORDER_EVENTS = """
CREATE FUNCTION engagement.pickup_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    shop text := notifications.store_name(NEW.store_id);
    code text := upper(left(replace(NEW.id::text, '-', ''), 6));
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'pickup.new',
            'New pickup order ' || code, NEW.note, '/seller/pickups');
    ELSIF NEW.status = OLD.status THEN
        RETURN NEW;
    ELSIF NEW.status = 'accepted' THEN
        PERFORM notifications.push(NEW.user_id, 'pickup.accepted',
            shop || ' accepted order ' || code, 'We will tell you when it is ready.',
            '/account/pickups');
    ELSIF NEW.status = 'ready' THEN
        PERFORM notifications.push(NEW.user_id, 'pickup.ready',
            'Order ' || code || ' is ready to collect at ' || shop,
            'Pay at the store when you collect it.', '/account/pickups');
    ELSIF NEW.status = 'cancelled' AND NEW.cancelled_by = 'store' THEN
        PERFORM notifications.push(NEW.user_id, 'pickup.cancelled',
            shop || ' cancelled order ' || code, NEW.reply, '/account/pickups');
    ELSIF NEW.status = 'cancelled' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'pickup.cancelled',
            'Order ' || code || ' cancelled by the buyer', NEW.note, '/seller/pickups');
    END IF;
    RETURN NEW;
END
$$
"""

ORDER_GUARD = """
CREATE FUNCTION engagement.guard_pickup() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    role text := platform.actor_role();
    allowed boolean;
BEGIN
    IF role = 'system' THEN
        RETURN NEW;
    END IF;
    IF NEW.store_id <> OLD.store_id OR NEW.user_id <> OLD.user_id
        OR NEW.total_paise <> OLD.total_paise THEN
        RAISE EXCEPTION 'order identity is fixed' USING ERRCODE = 'check_violation';
    END IF;
    IF role = 'seller' THEN
        allowed := (OLD.status, NEW.status) IN (
            ('placed', 'accepted'), ('accepted', 'ready'), ('ready', 'collected'),
            ('placed', 'cancelled'), ('accepted', 'cancelled'), ('ready', 'cancelled')
        ) AND (NEW.status <> 'cancelled' OR NEW.cancelled_by = 'store');
    ELSE
        allowed := OLD.status = 'placed' AND NEW.status = 'cancelled'
            AND NEW.cancelled_by = 'buyer' AND NEW.reply IS NOT DISTINCT FROM OLD.reply;
    END IF;
    IF NOT allowed THEN
        RAISE EXCEPTION 'order cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

MEMBERSHIP_EVENTS = """
CREATE FUNCTION notifications.membership_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.status = 'pending' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'membership.requested',
            'New request to join your store', 'Approve or block it on the Members page.',
            '/seller/members');
    ELSIF TG_OP = 'UPDATE' AND NEW.status = 'active' AND OLD.status = 'pending' THEN
        PERFORM notifications.push(NEW.user_id, 'membership.approved',
            'You are now a member of ' || notifications.store_name(NEW.store_id),
            'Members-only products and prices are open to you.',
            '/account/memberships');
    END IF;
    RETURN NEW;
END
$$
"""


def timestamps() -> list[sa.Column[Any]]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def owners() -> list[Any]:
    return [
        sa.Column("store_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
    ]


def owner_keys(table: str) -> list[Any]:
    return [
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.stores.id"], name=op.f(f"fk_{table}_store_id_stores")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["identity.users.id"], name=op.f(f"fk_{table}_user_id_users")
        ),
    ]


def create_notifications() -> None:
    op.execute("CREATE SCHEMA notifications")
    op.execute("REVOKE ALL ON SCHEMA notifications FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA notifications TO {RUNTIME_ROLES}")
    op.create_table(
        "notifications",
        sa.Column("id", sa.UUID(), nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("link", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("link LIKE '/%'", name=op.f("ck_notifications_link_local")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["identity.users.id"], name=op.f("fk_notifications_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        schema="notifications",
    )
    op.create_index(
        "ix_notifications_user_created",
        "notifications",
        ["user_id", sa.text("created_at DESC")],
        schema="notifications",
    )
    table = "notifications.notifications"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY notifications_system ON {table} FOR ALL "
        f"USING ({SYSTEM}) WITH CHECK ({SYSTEM})"
    )
    op.execute(f"CREATE POLICY notifications_mine_read ON {table} FOR SELECT USING ({MINE})")
    op.execute(
        f"CREATE POLICY notifications_mine_mark ON {table} FOR UPDATE "
        f"USING ({MINE}) WITH CHECK ({MINE})"
    )
    op.execute(f"GRANT SELECT, UPDATE (read_at) ON {table} TO {RUNTIME_ROLES}")
    op.execute(STORE_NAME)
    op.execute(PUSH)
    for function in ("push(uuid, text, text, text, text)", "store_name(uuid)"):
        op.execute(f"REVOKE EXECUTE ON FUNCTION notifications.{function} FROM PUBLIC")


def create_requests() -> None:
    op.create_table(
        "product_requests",
        sa.Column("id", sa.UUID(), nullable=False),
        *owners(),
        sa.Column("what", sa.Text(), nullable=False),
        sa.Column("details", sa.Text(), nullable=False, server_default=""),
        sa.Column("size", sa.Text(), nullable=False, server_default=""),
        sa.Column("colour", sa.Text(), nullable=False, server_default=""),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("budget_paise", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("reply_kind", sa.Text(), nullable=True),
        sa.Column("reply_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("quote_paise", sa.BigInteger(), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "status IN ('open', 'answered', 'closed', 'withdrawn')",
            name=op.f("ck_product_requests_status_known"),
        ),
        sa.CheckConstraint(
            "reply_kind IS NULL OR reply_kind IN "
            "('quote', 'alternative', 'visit', 'unavailable', 'message')",
            name=op.f("ck_product_requests_reply_kind_known"),
        ),
        sa.CheckConstraint(
            "char_length(what) BETWEEN 1 AND 200 AND char_length(details) <= 1000 "
            "AND char_length(size) <= 20 AND char_length(colour) <= 40 "
            "AND char_length(reply_text) <= 1000",
            name=op.f("ck_product_requests_text_bounded"),
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 1000 AND (budget_paise IS NULL OR budget_paise >= 0) "
            "AND (quote_paise IS NULL OR quote_paise >= 0)",
            name=op.f("ck_product_requests_numbers_in_range"),
        ),
        *owner_keys("product_requests"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_requests")),
        schema="engagement",
    )


def create_visits() -> None:
    op.create_table(
        "visits",
        sa.Column("id", sa.UUID(), nullable=False),
        *owners(),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("party_size", sa.SmallInteger(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("reply", sa.Text(), nullable=False, server_default=""),
        *timestamps(),
        sa.CheckConstraint(
            "status IN ('requested', 'confirmed', 'rescheduled', 'declined', 'cancelled')",
            name=op.f("ck_visits_status_known"),
        ),
        sa.CheckConstraint(
            "party_size BETWEEN 1 AND 20 AND char_length(note) <= 500 "
            "AND char_length(reply) <= 500",
            name=op.f("ck_visits_bounded"),
        ),
        *owner_keys("visits"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_visits")),
        schema="engagement",
    )


def create_pickups() -> None:
    op.create_table(
        "pickup_orders",
        sa.Column("id", sa.UUID(), nullable=False),
        *owners(),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("total_paise", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("reply", sa.Text(), nullable=False, server_default=""),
        sa.Column("cancelled_by", sa.Text(), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "status IN ('placed', 'accepted', 'ready', 'collected', 'cancelled')",
            name=op.f("ck_pickup_orders_status_known"),
        ),
        sa.CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('buyer', 'store')",
            name=op.f("ck_pickup_orders_cancelled_by_known"),
        ),
        sa.CheckConstraint(
            "total_paise >= 0 AND char_length(note) <= 500 AND char_length(reply) <= 500",
            name=op.f("ck_pickup_orders_bounded"),
        ),
        *owner_keys("pickup_orders"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pickup_orders")),
        sa.UniqueConstraint("store_id", "id", name=op.f("uq_pickup_orders_store_id")),
        schema="engagement",
    )
    op.create_table(
        "pickup_lines",
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("line_no", sa.SmallInteger(), nullable=False),
        *owners(),
        sa.Column("variant_id", sa.UUID(), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_paise", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 100 AND unit_paise >= 0 AND line_no BETWEEN 1 AND 50",
            name=op.f("ck_pickup_lines_in_range"),
        ),
        sa.ForeignKeyConstraint(
            ["store_id", "order_id"],
            ["engagement.pickup_orders.store_id", "engagement.pickup_orders.id"],
            name=op.f("fk_pickup_lines_store_id_pickup_orders"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["store_id", "variant_id"],
            ["catalog.variants.store_id", "catalog.variants.id"],
            name=op.f("fk_pickup_lines_store_id_variants"),
        ),
        *owner_keys("pickup_lines"),
        sa.PrimaryKeyConstraint("order_id", "line_no", name=op.f("pk_pickup_lines")),
        schema="engagement",
    )


def index_tables() -> None:
    for table in ("product_requests", "visits", "pickup_orders"):
        op.create_index(
            f"ix_{table}_store_created", table, ["store_id", "created_at"], schema="engagement"
        )
        op.create_index(
            f"ix_{table}_user_created", table, ["user_id", "created_at"], schema="engagement"
        )


def secure(table: str, updatable: str | None) -> None:
    name = f"engagement.{table}"
    op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {table}_system ON {name} FOR ALL USING ({SYSTEM}) WITH CHECK ({SYSTEM})"
    )
    op.execute(f"CREATE POLICY {table}_mine_read ON {name} FOR SELECT USING ({MINE})")
    op.execute(
        f"CREATE POLICY {table}_member_create ON {name} FOR INSERT "
        f"WITH CHECK ({MINE} AND {MEMBER_OF_LIVE_STORE})"
    )
    op.execute(f"CREATE POLICY {table}_seller_read ON {name} FOR SELECT USING ({SELLER})")
    grants = "SELECT, INSERT"
    if updatable is not None:
        op.execute(
            f"CREATE POLICY {table}_mine_update ON {name} FOR UPDATE "
            f"USING ({MINE}) WITH CHECK ({MINE})"
        )
        op.execute(
            f"CREATE POLICY {table}_seller_update ON {name} FOR UPDATE "
            f"USING ({SELLER}) WITH CHECK ({SELLER})"
        )
        grants += f", UPDATE ({updatable})"
    op.execute(f"GRANT {grants} ON {name} TO {RUNTIME_ROLES}")


def add_triggers() -> None:
    for sql in (REQUEST_GUARD, REQUEST_EVENTS, VISIT_GUARD, VISIT_EVENTS, ORDER_GUARD):
        op.execute(sql)
    op.execute(ORDER_EVENTS)
    pairs = (
        ("product_requests", "guard_request", "request_events"),
        ("visits", "guard_visit", "visit_events"),
        ("pickup_orders", "guard_pickup", "pickup_events"),
    )
    for table, guard, events in pairs:
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE UPDATE ON engagement.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION engagement.{guard}()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_events AFTER INSERT OR UPDATE ON engagement.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION engagement.{events}()"
        )
        op.execute(f"REVOKE EXECUTE ON FUNCTION engagement.{events}() FROM PUBLIC")
    op.execute(MEMBERSHIP_EVENTS)
    op.execute("REVOKE EXECUTE ON FUNCTION notifications.membership_events() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER memberships_notify AFTER INSERT OR UPDATE OF status "
        "ON membership.memberships FOR EACH ROW "
        "EXECUTE FUNCTION notifications.membership_events()"
    )


def upgrade() -> None:
    create_notifications()
    op.execute("CREATE SCHEMA engagement")
    op.execute("REVOKE ALL ON SCHEMA engagement FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA engagement TO {RUNTIME_ROLES}")
    create_requests()
    create_visits()
    create_pickups()
    index_tables()
    secure("product_requests", "status, reply_kind, reply_text, quote_paise, updated_at")
    secure("visits", "status, starts_at, reply, updated_at")
    secure("pickup_orders", "status, reply, cancelled_by, updated_at")
    secure("pickup_lines", None)
    add_triggers()


def downgrade() -> None:
    op.execute("DROP TRIGGER memberships_notify ON membership.memberships")
    op.execute("DROP SCHEMA engagement CASCADE")
    op.execute("DROP SCHEMA notifications CASCADE")
