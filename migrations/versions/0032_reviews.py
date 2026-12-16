from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "reviews"
RUNTIME_ROLES = "haatly_app, haatly_ops"
SYSTEM = "platform.actor_role() = 'system'"
ADMIN = "platform.actor_role() = 'admin'"
SHOPPER = "platform.actor_role() IN ('buyer', 'seller') AND user_id = platform.actor_user_id()"
AS_SELLER = "platform.actor_role() = 'seller'"
OWN_STORE = f"{AS_SELLER} AND store_id = platform.actor_store_id()"
WRITER = f"{AS_SELLER} AND from_store_id = platform.actor_store_id()"
READABLE = (
    "hidden_at IS NULL AND stores.is_live(store_id) AND (reviews.open_to_public(store_id) "
    "OR store_id IN (SELECT mine.store_id FROM membership.my_active_memberships AS mine))"
)

SHOWN = "SELECT shown.id FROM reviews.store_reviews AS shown"

PARTNER = """
CREATE FUNCTION trade.partners(wanted uuid[])
RETURNS TABLE (id uuid, name text, slug text, kinds text[], city text, is_live boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
    mine uuid := platform.actor_store_id();
BEGIN
    IF caller IS DISTINCT FROM 'seller' OR mine IS NULL THEN
        RETURN;
    END IF;
    PERFORM set_config('app.role', 'system', true);
    RETURN QUERY
    SELECT shop.id, shop.name, shop.slug, shop.kinds, shop.city,
           shop.status = 'active' AND shop.is_published
    FROM stores.stores AS shop
    WHERE shop.id = ANY(wanted) AND (
        shop.id = mine
        OR (shop.status = 'active' AND shop.is_published)
        OR EXISTS (
            SELECT 1 FROM trade.bulk_orders AS deal
            WHERE (deal.buyer_store_id = mine AND deal.seller_store_id = shop.id)
               OR (deal.buyer_store_id = shop.id AND deal.seller_store_id = mine)
        )
        OR EXISTS (
            SELECT 1 FROM trade.connections AS link
            WHERE (link.from_store_id = mine AND link.to_store_id = shop.id)
               OR (link.from_store_id = shop.id AND link.to_store_id = mine)
        )
        OR EXISTS (
            SELECT 1 FROM trade.enquiries AS thread
            WHERE (thread.from_store_id = mine AND thread.to_store_id = shop.id)
               OR (thread.from_store_id = shop.id AND thread.to_store_id = mine)
        )
    );
    PERFORM set_config('app.role', caller, true);
END
$$
"""

OPEN_TO_PUBLIC = """
CREATE FUNCTION reviews.open_to_public(target uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
    answer boolean;
BEGIN
    PERFORM set_config('app.role', 'system', true);
    SELECT shop.price_visibility = 'public' AND NOT EXISTS (
        SELECT 1 FROM catalog.products AS item
        WHERE item.store_id = shop.id AND item.status = 'active' AND item.visibility = 'members'
    ) INTO answer
    FROM stores.stores AS shop WHERE shop.id = target;
    PERFORM set_config('app.role', coalesce(caller, ''), true);
    RETURN coalesce(answer, false);
END
$$
"""

EVIDENCE = """
CREATE FUNCTION reviews.evidence(target uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
    person uuid := platform.actor_user_id();
    answer text;
BEGIN
    IF caller IS NULL OR caller NOT IN ('buyer', 'seller') OR person IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM set_config('app.role', 'system', true);
    SELECT CASE
        WHEN shop.owner_user_id = person THEN NULL
        WHEN EXISTS (
            SELECT 1 FROM engagement.pickup_orders AS slip
            WHERE slip.store_id = target AND slip.user_id = person AND slip.status = 'collected'
        ) THEN 'pickup'
        WHEN EXISTS (
            SELECT 1 FROM ordering.orders AS bought
            WHERE bought.store_id = target AND bought.buyer_user_id = person
              AND bought.status IN ('delivered', 'return_requested', 'completed')
        ) THEN 'order'
        WHEN EXISTS (
            SELECT 1 FROM engagement.visits AS seen
            WHERE seen.store_id = target AND seen.user_id = person
              AND seen.status = 'confirmed' AND seen.starts_at <= now()
        ) THEN 'visit'
    END INTO answer
    FROM stores.stores AS shop
    WHERE shop.id = target AND shop.status = 'active' AND shop.is_published;
    PERFORM set_config('app.role', caller, true);
    RETURN answer;
END
$$
"""

RATINGS = """
CREATE FUNCTION reviews.ratings(wanted uuid[])
RETURNS TABLE (store_id uuid, average numeric, amount bigint, members_only boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
    mine uuid := platform.actor_store_id();
BEGIN
    PERFORM set_config('app.role', 'system', true);
    RETURN QUERY
    SELECT shop.id, round(avg(entry.rating), 1), count(entry.id),
           NOT reviews.open_to_public(shop.id)
    FROM stores.stores AS shop
    LEFT JOIN reviews.store_reviews AS entry
        ON entry.store_id = shop.id AND entry.hidden_at IS NULL
    WHERE shop.id = ANY(wanted)
      AND ((shop.status = 'active' AND shop.is_published) OR shop.id = mine OR caller = 'admin')
    GROUP BY shop.id;
    PERFORM set_config('app.role', coalesce(caller, ''), true);
END
$$
"""

TRADED = """
CREATE FUNCTION reviews.traded(one uuid, other uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
SELECT EXISTS (
    SELECT 1 FROM trade.bulk_orders AS deal
    WHERE deal.status = 'completed'
      AND ((deal.buyer_store_id = one AND deal.seller_store_id = other)
        OR (deal.buyer_store_id = other AND deal.seller_store_id = one))
)
$$
"""

TRADE_AUTHORS = """
CREATE FUNCTION reviews.trade_authors(target uuid)
RETURNS TABLE (store_id uuid, name text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    caller text := current_setting('app.role', true);
    mine uuid := platform.actor_store_id();
BEGIN
    IF caller IS DISTINCT FROM 'seller' OR mine IS NULL THEN
        RETURN;
    END IF;
    PERFORM set_config('app.role', 'system', true);
    RETURN QUERY
    SELECT shop.id, shop.name
    FROM reviews.trade_reviews AS entry
    JOIN stores.stores AS shop ON shop.id = entry.from_store_id
    WHERE entry.to_store_id = target
      AND (target = mine OR shop.id = mine OR (shop.status = 'active' AND shop.is_published));
    PERFORM set_config('app.role', caller, true);
END
$$
"""

REVIEW_GUARD = """
CREATE FUNCTION reviews.guard_review() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    role text := platform.actor_role();
    written boolean := (NEW.rating, NEW.body, NEW.updated_at)
        IS DISTINCT FROM (OLD.rating, OLD.body, OLD.updated_at);
    answered boolean := (NEW.reply, NEW.replied_at) IS DISTINCT FROM (OLD.reply, OLD.replied_at);
    moderated boolean := NEW.hidden_at IS DISTINCT FROM OLD.hidden_at;
    allowed boolean;
BEGIN
    IF role = 'system' THEN
        RETURN NEW;
    END IF;
    IF role = 'admin' THEN
        allowed := NOT written AND NOT answered;
    ELSIF role = 'seller' AND OLD.store_id = platform.actor_store_id() THEN
        allowed := NOT written AND NOT moderated;
    ELSE
        allowed := NOT answered AND NOT moderated AND OLD.hidden_at IS NULL;
    END IF;
    IF NOT allowed THEN
        RAISE EXCEPTION 'this part of a review belongs to someone else'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

REVIEW_EVENTS = """
CREATE FUNCTION reviews.review_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    shop text := notifications.store_name(NEW.store_id);
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM notifications.push(stores.owner_of(NEW.store_id), 'review.new',
            'New review: ' || NEW.rating || ' out of 5', left(NEW.body, 200), '/seller/reviews');
    ELSIF NEW.reply IS NOT NULL AND OLD.reply IS NULL THEN
        PERFORM notifications.push(NEW.user_id, 'review.reply',
            shop || ' replied to your review', left(NEW.reply, 200), '/account/reviews');
    ELSIF NEW.hidden_at IS NOT NULL AND OLD.hidden_at IS NULL THEN
        PERFORM notifications.push(NEW.user_id, 'review.hidden',
            'Your review of ' || shop || ' was hidden', 'An administrator hid it after a report.',
            '/account/reviews');
    END IF;
    RETURN NEW;
END
$$
"""

TRADE_EVENTS = """
CREATE FUNCTION reviews.trade_review_events() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM notifications.push(stores.owner_of(NEW.to_store_id), 'trade.review',
        notifications.store_name(NEW.from_store_id) || ' reviewed you as a trade partner',
        left(NEW.body, 200), '/seller/trade/stores/' || NEW.to_store_id);
    RETURN NEW;
END
$$
"""

CALLABLE = (
    "trade.partners(uuid[])",
    "reviews.open_to_public(uuid)",
    "reviews.evidence(uuid)",
    "reviews.ratings(uuid[])",
    "reviews.trade_authors(uuid)",
)


def moment(name: str, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def entry_columns() -> list[Any]:
    return [
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        moment("created_at"),
        moment("updated_at"),
    ]


def foreign_key(table: str, column: str, target: str, **options: Any) -> sa.ForeignKeyConstraint:
    referred = target.split(".")[1]
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{referred}"), **options
    )


ENTRY_VALID = "rating BETWEEN 1 AND 5 AND char_length(body) BETWEEN 1 AND 1000"


def create_store_reviews() -> None:
    op.create_table(
        "store_reviews",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("store_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        *entry_columns(),
        sa.Column("verified_by", sa.Text(), nullable=False),
        sa.Column("reply", sa.Text(), nullable=True),
        moment("replied_at", nullable=True),
        moment("hidden_at", nullable=True),
        sa.CheckConstraint(ENTRY_VALID, name=op.f("ck_store_reviews_entry_valid")),
        sa.CheckConstraint(
            "verified_by IN ('pickup', 'visit', 'order')",
            name=op.f("ck_store_reviews_verified_known"),
        ),
        sa.CheckConstraint(
            "(reply IS NULL) = (replied_at IS NULL) "
            "AND (reply IS NULL OR char_length(reply) BETWEEN 1 AND 1000)",
            name=op.f("ck_store_reviews_reply_valid"),
        ),
        foreign_key("store_reviews", "store_id", "stores.stores"),
        foreign_key("store_reviews", "user_id", "identity.users"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_store_reviews")),
        sa.UniqueConstraint("store_id", "user_id", name=op.f("uq_store_reviews_store_id_user_id")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_store_reviews_store", "store_reviews", ["store_id", "created_at", "id"], schema=SCHEMA
    )
    op.create_index("ix_store_reviews_user", "store_reviews", ["user_id"], schema=SCHEMA)


def create_reports() -> None:
    op.create_table(
        "review_reports",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("review_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        moment("created_at"),
        moment("resolved_at", nullable=True),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 1 AND 300", name=op.f("ck_review_reports_reason_bounded")
        ),
        foreign_key("review_reports", "review_id", "reviews.store_reviews", ondelete="CASCADE"),
        foreign_key("review_reports", "user_id", "identity.users"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_reports")),
        sa.UniqueConstraint(
            "review_id", "user_id", name=op.f("uq_review_reports_review_id_user_id")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_review_reports_waiting",
        "review_reports",
        ["review_id"],
        schema=SCHEMA,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )


def create_trade_reviews() -> None:
    op.create_table(
        "trade_reviews",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("from_store_id", sa.UUID(), nullable=False),
        sa.Column("to_store_id", sa.UUID(), nullable=False),
        *entry_columns(),
        sa.CheckConstraint(
            f"{ENTRY_VALID} AND from_store_id <> to_store_id",
            name=op.f("ck_trade_reviews_entry_valid"),
        ),
        foreign_key("trade_reviews", "from_store_id", "stores.stores"),
        foreign_key("trade_reviews", "to_store_id", "stores.stores"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_reviews")),
        sa.UniqueConstraint(
            "from_store_id", "to_store_id", name=op.f("uq_trade_reviews_from_store_id_to_store_id")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_trade_reviews_to_store", "trade_reviews", ["to_store_id", "created_at"], schema=SCHEMA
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
    op.execute(f"REVOKE ALL ON {name} FROM {RUNTIME_ROLES}")
    op.execute(f"GRANT {grants} ON {name} TO {RUNTIME_ROLES}")


def secure_tables() -> None:
    secure(
        "store_reviews",
        {
            "readers": f"FOR SELECT USING ({READABLE})",
            "author_read": f"FOR SELECT USING ({SHOPPER})",
            "store_read": f"FOR SELECT USING ({OWN_STORE})",
            "admin_read": f"FOR SELECT USING ({ADMIN})",
            "author_write": (
                f"FOR INSERT WITH CHECK ({SHOPPER} AND reply IS NULL AND hidden_at IS NULL "
                "AND verified_by = reviews.evidence(store_id))"
            ),
            "author_edit": f"FOR UPDATE USING ({SHOPPER}) WITH CHECK ({SHOPPER})",
            "author_remove": f"FOR DELETE USING ({SHOPPER} AND hidden_at IS NULL)",
            "store_reply": f"FOR UPDATE USING ({OWN_STORE}) WITH CHECK ({OWN_STORE})",
            "admin_moderate": f"FOR UPDATE USING ({ADMIN}) WITH CHECK ({ADMIN})",
        },
        "SELECT, INSERT, DELETE, UPDATE (rating, body, updated_at, reply, replied_at, hidden_at)",
    )
    secure(
        "review_reports",
        {
            "reporter_read": f"FOR SELECT USING ({SHOPPER})",
            "admin_read": f"FOR SELECT USING ({ADMIN})",
            "report": (
                f"FOR INSERT WITH CHECK ({SHOPPER} AND resolved_at IS NULL AND review_id IN "
                f"({SHOWN}))"
            ),
            "admin_resolve": f"FOR UPDATE USING ({ADMIN}) WITH CHECK ({ADMIN})",
        },
        "SELECT, INSERT, UPDATE (resolved_at)",
    )
    secure(
        "trade_reviews",
        {
            "sellers_read": (
                f"FOR SELECT USING ({AS_SELLER} AND (from_store_id = platform.actor_store_id() "
                "OR to_store_id = platform.actor_store_id() OR stores.is_live(to_store_id)))"
            ),
            "write": (
                f"FOR INSERT WITH CHECK ({WRITER} AND reviews.traded(from_store_id, to_store_id))"
            ),
            "edit": f"FOR UPDATE USING ({WRITER}) WITH CHECK ({WRITER})",
            "remove": f"FOR DELETE USING ({WRITER})",
        },
        "SELECT, INSERT, DELETE, UPDATE (rating, body, updated_at)",
    )


def add_triggers() -> None:
    for sql in (REVIEW_GUARD, REVIEW_EVENTS, TRADE_EVENTS):
        op.execute(sql)
    triggers = (
        ("store_reviews_guard", "BEFORE UPDATE", "store_reviews", "guard_review"),
        ("store_reviews_events", "AFTER INSERT OR UPDATE", "store_reviews", "review_events"),
        ("trade_reviews_events", "AFTER INSERT", "trade_reviews", "trade_review_events"),
    )
    for name, timing, table, function in triggers:
        op.execute(
            f"CREATE TRIGGER {name} {timing} ON {SCHEMA}.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.{function}()"
        )
    for function in ("review_events", "trade_review_events"):
        op.execute(f"REVOKE EXECUTE ON FUNCTION {SCHEMA}.{function}() FROM PUBLIC")


def upgrade() -> None:
    op.execute(PARTNER)
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    op.execute(f"REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {RUNTIME_ROLES}")
    create_store_reviews()
    create_reports()
    create_trade_reviews()
    for sql in (OPEN_TO_PUBLIC, EVIDENCE, RATINGS, TRADED, TRADE_AUTHORS):
        op.execute(sql)
    for function in CALLABLE:
        op.execute(f"REVOKE EXECUTE ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO {RUNTIME_ROLES}")
    secure_tables()
    add_triggers()


def downgrade() -> None:
    op.execute(f"DROP SCHEMA {SCHEMA} CASCADE")
    op.execute("DROP FUNCTION trade.partners(uuid[])")
