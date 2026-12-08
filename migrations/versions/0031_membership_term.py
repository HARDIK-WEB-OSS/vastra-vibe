from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SELLER = "store_id = platform.actor_store_id() AND platform.actor_role() = 'seller'"
ME = "user_id = platform.actor_user_id()"
HOLDS_INVITATION = (
    "EXISTS (SELECT 1 FROM membership.invitations AS held "
    "WHERE held.store_id = memberships.store_id "
    "AND held.accepted_by_user_id = platform.actor_user_id() "
    "AND held.token_hash = current_setting('app.invitation_token_hash', true) "
    "AND memberships.ends_at IS NOT DISTINCT FROM "
    "held.accepted_at + make_interval(hours => held.member_days * 24))"
)
OLD_HOLDS_INVITATION = (
    "EXISTS (SELECT 1 FROM membership.invitations AS held "
    "WHERE held.store_id = memberships.store_id "
    "AND held.accepted_by_user_id = platform.actor_user_id() "
    "AND held.token_hash = current_setting('app.invitation_token_hash', true))"
)
REQUESTED = (
    f"{ME} AND level = 'connected' AND status = 'pending' AND stores.is_live(store_id) "
    "AND stores.owner_of(store_id) IS DISTINCT FROM platform.actor_user_id()"
)
ENDED = "ends_at IS NOT NULL AND ends_at <= now()"


def invited(holds: str) -> str:
    return f"{ME} AND level = 'seller_added' AND status = 'active' AND {holds}"


ACTIVE_VIEW = """
CREATE OR REPLACE VIEW membership.my_active_memberships WITH (security_invoker = true) AS
SELECT store_id
FROM membership.memberships
WHERE user_id = platform.actor_user_id() AND status = 'active'{term}
"""

MEMBER_POLICIES = (
    "memberships_self_request",
    "memberships_self_invited",
    "memberships_self_upgrade",
)


def member_policies(holds: str, requested: str) -> tuple[str, ...]:
    return (
        f"CREATE POLICY memberships_self_request ON membership.memberships FOR INSERT "
        f"WITH CHECK ({requested})",
        f"CREATE POLICY memberships_self_invited ON membership.memberships FOR INSERT "
        f"WITH CHECK ({invited(holds)})",
        f"CREATE POLICY memberships_self_upgrade ON membership.memberships FOR UPDATE "
        f"USING ({ME}) WITH CHECK ({invited(holds)})",
    )


def replace_member_policies(holds: str, requested: str) -> None:
    for name in MEMBER_POLICIES:
        op.execute(f"DROP POLICY {name} ON membership.memberships")
    for policy in member_policies(holds, requested):
        op.execute(policy)


def upgrade() -> None:
    op.add_column(
        "memberships",
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        schema="membership",
    )
    op.add_column(
        "invitations",
        sa.Column("member_days", sa.Integer(), nullable=True),
        schema="membership",
    )
    op.create_check_constraint(
        "ck_invitations_member_days_range",
        "invitations",
        "member_days IS NULL OR member_days BETWEEN 1 AND 3650",
        schema="membership",
    )
    op.execute("GRANT UPDATE (ends_at) ON membership.memberships TO haatly_app")
    op.execute(ACTIVE_VIEW.format(term=" AND (ends_at IS NULL OR ends_at > now())"))
    replace_member_policies(HOLDS_INVITATION, f"{REQUESTED} AND ends_at IS NULL")
    op.execute(
        f"CREATE POLICY memberships_seller_remove ON membership.memberships FOR DELETE "
        f"USING ({SELLER})"
    )
    op.execute(
        f"CREATE POLICY memberships_self_forget_ended ON membership.memberships FOR DELETE "
        f"USING ({ME} AND status = 'active' AND {ENDED})"
    )


def downgrade() -> None:
    op.execute("DROP POLICY memberships_self_forget_ended ON membership.memberships")
    op.execute("DROP POLICY memberships_seller_remove ON membership.memberships")
    replace_member_policies(OLD_HOLDS_INVITATION, REQUESTED)
    op.execute(ACTIVE_VIEW.format(term=""))
    op.execute("REVOKE UPDATE (ends_at) ON membership.memberships FROM haatly_app")
    op.drop_constraint("ck_invitations_member_days_range", "invitations", schema="membership")
    op.drop_column("invitations", "member_days", schema="membership")
    op.drop_column("memberships", "ends_at", schema="membership")
