from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "trade"
RUNTIME_ROLES = "haatly_app, haatly_ops"
SYSTEM = "platform.actor_role() = 'system'"
AS_SELLER = "platform.actor_role() = 'seller'"


def party(*columns: str) -> str:
    sides = " OR ".join(f"{column} = platform.actor_store_id()" for column in columns)
    return f"{AS_SELLER} AND ({sides})"


CONNECTED = """
CREATE FUNCTION trade.connected(one uuid, other uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
SELECT EXISTS (
    SELECT 1 FROM trade.connections AS link
    WHERE link.status = 'accepted'
      AND ((link.from_store_id = one AND link.to_store_id = other)
        OR (link.from_store_id = other AND link.to_store_id = one))
)
$$
"""

CONNECTION_GUARD = """
CREATE FUNCTION trade.guard_connection() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF platform.actor_role() = 'system' THEN
        RETURN NEW;
    END IF;
    IF NEW.from_store_id <> OLD.from_store_id OR NEW.to_store_id <> OLD.to_store_id
        OR OLD.status <> 'pending' OR NEW.status NOT IN ('accepted', 'declined')
        OR platform.actor_store_id() IS DISTINCT FROM NEW.to_store_id THEN
        RAISE EXCEPTION 'only the invited store answers a connection request'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

CONNECTION_EVENTS = """
CREATE FUNCTION trade.connection_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM notifications.push(stores.owner_of(NEW.to_store_id), 'trade.connect',
            notifications.store_name(NEW.from_store_id) || ' wants to connect', NEW.note,
            '/seller/trade');
    ELSIF NEW.status = 'accepted' AND OLD.status = 'pending' THEN
        PERFORM notifications.push(stores.owner_of(NEW.from_store_id), 'trade.connected',
            notifications.store_name(NEW.to_store_id) || ' accepted your connection', '',
            '/seller/trade/stores/' || NEW.to_store_id);
    END IF;
    RETURN NEW;
END
$$
"""

MESSAGE_EVENTS = """
CREATE FUNCTION trade.message_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
    asked uuid;
    answered uuid;
BEGIN
    PERFORM set_config('app.role', 'system', true);
    SELECT from_store_id, to_store_id INTO asked, answered
    FROM trade.enquiries WHERE id = NEW.enquiry_id;
    PERFORM set_config('app.role', coalesce(caller, ''), true);
    PERFORM notifications.push(
        stores.owner_of(CASE WHEN NEW.store_id = asked THEN answered ELSE asked END),
        'trade.message', notifications.store_name(NEW.store_id) || ' sent you a message',
        left(NEW.body, 200), '/seller/trade/enquiries/' || NEW.enquiry_id);
    RETURN NEW;
END
$$
"""

ORDER_GUARD = """
CREATE FUNCTION trade.guard_bulk_order() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor uuid := platform.actor_store_id();
    allowed boolean;
BEGIN
    IF platform.actor_role() = 'system' THEN
        RETURN NEW;
    END IF;
    IF NEW.buyer_store_id <> OLD.buyer_store_id OR NEW.seller_store_id <> OLD.seller_store_id THEN
        RAISE EXCEPTION 'order parties are fixed' USING ERRCODE = 'check_violation';
    END IF;
    IF actor = NEW.seller_store_id THEN
        allowed := (OLD.status, NEW.status) IN (
            ('requested', 'quoted'), ('quoted', 'quoted'), ('requested', 'accepted'),
            ('requested', 'declined'), ('quoted', 'declined'),
            ('accepted', 'dispatched'), ('dispatched', 'completed'), ('accepted', 'completed')
        );
    ELSIF actor = NEW.buyer_store_id THEN
        allowed := NEW.total_paise = OLD.total_paise AND NEW.reply = OLD.reply AND (
            (OLD.status, NEW.status) IN (
                ('quoted', 'accepted'), ('requested', 'cancelled'), ('quoted', 'cancelled')
            )
        );
    ELSE
        allowed := false;
    END IF;
    IF NOT allowed THEN
        RAISE EXCEPTION 'bulk order cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

ORDER_EVENTS = """
CREATE FUNCTION trade.bulk_order_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    code text := upper(left(replace(NEW.id::text, '-', ''), 6));
    buyer text := notifications.store_name(NEW.buyer_store_id);
    seller text := notifications.store_name(NEW.seller_store_id);
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM notifications.push(stores.owner_of(NEW.seller_store_id), 'bulk.new',
            buyer || ' placed bulk order ' || code, NEW.note, '/seller/trade/orders');
    ELSIF NEW.status = OLD.status AND NEW.total_paise = OLD.total_paise THEN
        RETURN NEW;
    ELSIF NEW.status IN ('accepted', 'cancelled')
        AND platform.actor_store_id() = NEW.buyer_store_id THEN
        PERFORM notifications.push(stores.owner_of(NEW.seller_store_id), 'bulk.' || NEW.status,
            buyer || ' ' || NEW.status || ' bulk order ' || code, '', '/seller/trade/orders');
    ELSE
        PERFORM notifications.push(stores.owner_of(NEW.buyer_store_id), 'bulk.' || NEW.status,
            'Bulk order ' || code || ' from ' || seller || ': ' || replace(NEW.status, '_', ' '),
            NEW.reply, '/seller/trade/orders');
    END IF;
    RETURN NEW;
END
$$
"""


def moments() -> list[Any]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def store_key(table: str, column: str) -> Any:
    return sa.ForeignKeyConstraint(
        [column], ["stores.stores.id"], name=op.f(f"fk_{table}_{column}_stores")
    )


def create_connections() -> None:
    op.create_table(
        "connections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("from_store_id", sa.UUID(), nullable=False),
        sa.Column("to_store_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        *moments(),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined')",
            name=op.f("ck_connections_status_known"),
        ),
        sa.CheckConstraint(
            "from_store_id <> to_store_id AND char_length(note) <= 300",
            name=op.f("ck_connections_valid"),
        ),
        store_key("connections", "from_store_id"),
        store_key("connections", "to_store_id"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connections")),
        schema=SCHEMA,
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_connections_pair ON trade.connections "
        "(least(from_store_id, to_store_id), greatest(from_store_id, to_store_id))"
    )
    op.create_index("ix_connections_to_store", "connections", ["to_store_id"], schema=SCHEMA)


def create_enquiries() -> None:
    op.create_table(
        "enquiries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("from_store_id", sa.UUID(), nullable=False),
        sa.Column("to_store_id", sa.UUID(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        *moments(),
        sa.CheckConstraint(
            "from_store_id <> to_store_id AND char_length(subject) BETWEEN 1 AND 200",
            name=op.f("ck_enquiries_valid"),
        ),
        store_key("enquiries", "from_store_id"),
        store_key("enquiries", "to_store_id"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_enquiries")),
        schema=SCHEMA,
    )
    for side in ("from_store_id", "to_store_id"):
        op.create_index(f"ix_enquiries_{side}", "enquiries", [side, "updated_at"], schema=SCHEMA)
    op.create_table(
        "enquiry_messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("enquiry_id", sa.UUID(), nullable=False),
        sa.Column("store_id", sa.UUID(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(body) BETWEEN 1 AND 2000", name=op.f("ck_enquiry_messages_body_bounded")
        ),
        sa.ForeignKeyConstraint(
            ["enquiry_id"],
            ["trade.enquiries.id"],
            name=op.f("fk_enquiry_messages_enquiry_id_enquiries"),
            ondelete="CASCADE",
        ),
        store_key("enquiry_messages", "store_id"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_enquiry_messages")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_enquiry_messages_enquiry",
        "enquiry_messages",
        ["enquiry_id", "created_at"],
        schema=SCHEMA,
    )


def create_terms() -> None:
    op.create_table(
        "wholesale_terms",
        sa.Column("variant_id", sa.UUID(), nullable=False),
        sa.Column("store_id", sa.UUID(), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("price_paise", sa.BigInteger(), nullable=False),
        sa.Column("min_quantity", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "price_paise > 0 AND min_quantity BETWEEN 1 AND 100000",
            name=op.f("ck_wholesale_terms_in_range"),
        ),
        sa.ForeignKeyConstraint(
            ["store_id", "variant_id"],
            ["catalog.variants.store_id", "catalog.variants.id"],
            name=op.f("fk_wholesale_terms_store_id_variants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("variant_id", name=op.f("pk_wholesale_terms")),
        schema=SCHEMA,
    )
    op.create_index("ix_wholesale_terms_store", "wholesale_terms", ["store_id"], schema=SCHEMA)


def create_bulk_orders() -> None:
    op.create_table(
        "bulk_orders",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("buyer_store_id", sa.UUID(), nullable=False),
        sa.Column("seller_store_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("total_paise", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("reply", sa.Text(), nullable=False, server_default=""),
        *moments(),
        sa.CheckConstraint(
            "status IN ('requested', 'quoted', 'accepted', 'dispatched', 'completed', "
            "'declined', 'cancelled')",
            name=op.f("ck_bulk_orders_status_known"),
        ),
        sa.CheckConstraint(
            "buyer_store_id <> seller_store_id AND total_paise >= 0 "
            "AND char_length(note) <= 1000 AND char_length(reply) <= 1000",
            name=op.f("ck_bulk_orders_valid"),
        ),
        store_key("bulk_orders", "buyer_store_id"),
        store_key("bulk_orders", "seller_store_id"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_orders")),
        schema=SCHEMA,
    )
    for side in ("buyer_store_id", "seller_store_id"):
        op.create_index(
            f"ix_bulk_orders_{side}", "bulk_orders", [side, "created_at"], schema=SCHEMA
        )
    op.create_table(
        "bulk_lines",
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("line_no", sa.SmallInteger(), nullable=False),
        sa.Column("buyer_store_id", sa.UUID(), nullable=False),
        sa.Column("seller_store_id", sa.UUID(), nullable=False),
        sa.Column("variant_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_paise", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 100000 AND unit_paise >= 0 AND line_no BETWEEN 1 AND 50",
            name=op.f("ck_bulk_lines_in_range"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["trade.bulk_orders.id"],
            name=op.f("fk_bulk_lines_order_id_bulk_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("order_id", "line_no", name=op.f("pk_bulk_lines")),
        schema=SCHEMA,
    )


def secure(table: str, policies: dict[str, str], grants: str) -> None:
    name = f"{SCHEMA}.{table}"
    op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {table}_system ON {name} FOR ALL USING ({SYSTEM}) WITH CHECK ({SYSTEM})"
    )
    for policy, clause in policies.items():
        op.execute(f"CREATE POLICY {table}_{policy} ON {name} {clause}")
    op.execute(f"GRANT {grants} ON {name} TO {RUNTIME_ROLES}")


def secure_tables() -> None:
    both = party("from_store_id", "to_store_id")
    secure(
        "connections",
        {
            "parties_read": f"FOR SELECT USING ({both})",
            "ask": (
                f"FOR INSERT WITH CHECK ({party('from_store_id')} AND status = 'pending' "
                "AND stores.is_live(to_store_id))"
            ),
            "answer": f"FOR UPDATE USING ({party('to_store_id')}) WITH CHECK ({both})",
        },
        "SELECT, INSERT, UPDATE (status, updated_at)",
    )
    secure(
        "enquiries",
        {
            "parties_read": f"FOR SELECT USING ({both})",
            "ask": (
                f"FOR INSERT WITH CHECK ({party('from_store_id')} AND stores.is_live(to_store_id))"
            ),
            "touch": f"FOR UPDATE USING ({both}) WITH CHECK ({both})",
        },
        "SELECT, INSERT, UPDATE (updated_at)",
    )
    in_thread = (
        "EXISTS (SELECT 1 FROM trade.enquiries AS thread "
        "WHERE thread.id = enquiry_id "
        "AND (thread.from_store_id = platform.actor_store_id() "
        "OR thread.to_store_id = platform.actor_store_id()))"
    )
    secure(
        "enquiry_messages",
        {
            "parties_read": f"FOR SELECT USING ({AS_SELLER} AND {in_thread})",
            "write": f"FOR INSERT WITH CHECK ({party('store_id')} AND {in_thread})",
        },
        "SELECT, INSERT",
    )
    secure(
        "wholesale_terms",
        {
            "own": f"FOR ALL USING ({party('store_id')}) WITH CHECK ({party('store_id')})",
            "connected_read": (
                f"FOR SELECT USING ({AS_SELLER} "
                "AND trade.connected(platform.actor_store_id(), store_id))"
            ),
        },
        "SELECT, INSERT, DELETE, UPDATE (title, label, price_paise, min_quantity, updated_at)",
    )
    sides = party("buyer_store_id", "seller_store_id")
    secure(
        "bulk_orders",
        {
            "parties_read": f"FOR SELECT USING ({sides})",
            "place": (
                f"FOR INSERT WITH CHECK ({party('buyer_store_id')} AND status = 'requested' "
                "AND trade.connected(buyer_store_id, seller_store_id))"
            ),
            "move": f"FOR UPDATE USING ({sides}) WITH CHECK ({sides})",
        },
        "SELECT, INSERT, UPDATE (status, total_paise, reply, updated_at)",
    )
    secure(
        "bulk_lines",
        {
            "parties_read": f"FOR SELECT USING ({sides})",
            "place": (
                f"FOR INSERT WITH CHECK ({party('buyer_store_id')} "
                "AND trade.connected(buyer_store_id, seller_store_id))"
            ),
        },
        "SELECT, INSERT",
    )


def add_triggers() -> None:
    for sql in (CONNECTION_GUARD, CONNECTION_EVENTS, MESSAGE_EVENTS, ORDER_GUARD, ORDER_EVENTS):
        op.execute(sql)
    triggers = (
        ("connections_guard", "BEFORE UPDATE", "connections", "guard_connection"),
        ("connections_events", "AFTER INSERT OR UPDATE", "connections", "connection_events"),
        ("enquiry_messages_events", "AFTER INSERT", "enquiry_messages", "message_events"),
        ("bulk_orders_guard", "BEFORE UPDATE", "bulk_orders", "guard_bulk_order"),
        ("bulk_orders_events", "AFTER INSERT OR UPDATE", "bulk_orders", "bulk_order_events"),
    )
    for name, timing, table, function in triggers:
        op.execute(
            f"CREATE TRIGGER {name} {timing} ON {SCHEMA}.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.{function}()"
        )
    for function in ("connection_events", "message_events", "bulk_order_events"):
        op.execute(f"REVOKE EXECUTE ON FUNCTION {SCHEMA}.{function}() FROM PUBLIC")


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    op.execute(f"REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {RUNTIME_ROLES}")
    create_connections()
    op.execute(CONNECTED)
    create_enquiries()
    create_terms()
    create_bulk_orders()
    secure_tables()
    add_triggers()


def downgrade() -> None:
    op.execute(f"DROP SCHEMA {SCHEMA} CASCADE")
