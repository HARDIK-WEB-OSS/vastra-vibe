from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field

from haatly.identity.public import accounts_of
from haatly.membership.app.memberships import (
    AlreadyDecidedError,
    AlreadyMemberError,
    InvalidInvitationError,
    JoinRefusedError,
    MembershipNotFoundError,
    Memberships,
)
from haatly.membership.domain.model import (
    MAX_INVITATION_DAYS,
    MAX_MEMBER_DAYS,
    Invitation,
    Membership,
    MembershipLevel,
    MembershipStatus,
)
from haatly.platform.public import (
    ApiError,
    NonBlank,
    NulStripped,
    PageAfter,
    PageSize,
    bounded,
    examples,
    page_body,
)
from haatly.stores.public import ContextDep, SellerContextDep, UserContextDep

LabelText = Annotated[str, NulStripped, bounded(100), NonBlank]
TokenText = Annotated[str, NulStripped, bounded(100), NonBlank]


MemberDays = Annotated[int | None, Field(default=None, ge=1, le=MAX_MEMBER_DAYS)]


class NewInvitation(BaseModel):
    model_config = examples({"label": "{new_name}", "expires_in_days": 7, "member_days": 90})
    label: LabelText
    expires_in_days: int = Field(default=7, ge=1, le=MAX_INVITATION_DAYS)
    member_days: MemberDays = None


class MemberTerm(BaseModel):
    model_config = examples({"member_days": 90})
    member_days: MemberDays = None


class InvitationAcceptance(BaseModel):
    model_config = examples({"token": "{invitation_token}"})
    token: TokenText


MembershipState = Literal["pending", "active", "blocked", "expired"]


def state_of(membership: Membership) -> MembershipState:
    if membership.status is MembershipStatus.ACTIVE and membership.has_ended(datetime.now(UTC)):
        return "expired"
    return membership.status.value


class MembershipOut(BaseModel):
    id: UUID
    store_id: UUID
    level: MembershipLevel
    status: MembershipState
    ends_at: datetime | None

    @classmethod
    def of(cls, membership: Membership) -> "MembershipOut":
        return cls(
            id=membership.id,
            store_id=membership.store_id,
            level=membership.level,
            status=state_of(membership),
            ends_at=membership.ends_at,
        )


class MemberOut(MembershipOut):
    user_id: UUID
    email: str


class InvitationOut(BaseModel):
    id: UUID
    label: str
    expires_at: datetime
    member_days: int | None
    accepted: bool
    revoked: bool

    @classmethod
    def of(cls, invitation: Invitation) -> "InvitationOut":
        return cls(
            id=invitation.id,
            label=invitation.label,
            expires_at=invitation.expires_at,
            member_days=invitation.member_days,
            accepted=invitation.accepted_at is not None,
            revoked=invitation.revoked_at is not None,
        )


class IssuedInvitationOut(InvitationOut):
    token: str


def memberships_of(request: Request) -> Memberships:
    memberships: Memberships = request.app.state.memberships
    return memberships


MembershipsDep = Annotated[Memberships, Depends(memberships_of)]
NOT_FOUND = ApiError(status.HTTP_404_NOT_FOUND, "not_found", "not found")

router = APIRouter()


@router.post("/stores/{store_id}/join", status_code=status.HTTP_201_CREATED)
async def join_store(
    store_id: UUID, context: UserContextDep, memberships: MembershipsDep
) -> MembershipOut:
    try:
        return MembershipOut.of(await memberships.request_join(context, store_id))
    except MembershipNotFoundError as error:
        raise NOT_FOUND from error
    except JoinRefusedError as error:
        raise ApiError(403, "join_refused", "you cannot join this store") from error


@router.get("/me/memberships")
async def my_memberships(
    context: UserContextDep, memberships: MembershipsDep, after: PageAfter, limit: PageSize = 50
) -> dict[str, Any]:
    return page_body(await memberships.mine(context, limit, after), MembershipOut.of)


@router.get("/seller/members")
async def store_members(
    context: SellerContextDep,
    memberships: MembershipsDep,
    request: Request,
    after: PageAfter,
    limit: PageSize = 50,
) -> dict[str, Any]:
    page = await memberships.of_my_store(context, limit, after)
    emails = await accounts_of(request).emails([member.user_id for member in page.items])

    def member_out(member: Membership) -> MemberOut:
        return MemberOut(
            id=member.id,
            store_id=member.store_id,
            level=member.level,
            status=state_of(member),
            ends_at=member.ends_at,
            user_id=member.user_id,
            email=emails.get(member.user_id, ""),
        )

    return page_body(page, member_out)


async def decide(
    context: Any,
    memberships: Memberships,
    membership_id: UUID,
    *,
    approve: bool,
    member_days: int | None = None,
) -> MembershipOut:
    try:
        decided = await memberships.decide(context, membership_id, approve, member_days)
        return MembershipOut.of(decided)
    except MembershipNotFoundError as error:
        raise NOT_FOUND from error
    except AlreadyDecidedError as error:
        raise ApiError(409, "already_decided", "this request was already decided") from error


@router.post("/seller/members/{membership_id}/approve")
async def approve_member(
    membership_id: UUID,
    context: SellerContextDep,
    memberships: MembershipsDep,
    body: MemberTerm | None = None,
) -> MembershipOut:
    days = body.member_days if body is not None else None
    return await decide(context, memberships, membership_id, approve=True, member_days=days)


@router.put("/seller/members/{membership_id}/term")
async def set_member_term(
    membership_id: UUID, body: MemberTerm, context: SellerContextDep, memberships: MembershipsDep
) -> MembershipOut:
    try:
        return MembershipOut.of(
            await memberships.set_term(context, membership_id, body.member_days)
        )
    except MembershipNotFoundError as error:
        raise NOT_FOUND from error


@router.delete("/seller/members/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    membership_id: UUID, context: SellerContextDep, memberships: MembershipsDep
) -> None:
    try:
        await memberships.remove(context, membership_id)
    except MembershipNotFoundError as error:
        raise NOT_FOUND from error


@router.post("/seller/members/{membership_id}/block")
async def block_member(
    membership_id: UUID, context: SellerContextDep, memberships: MembershipsDep
) -> MembershipOut:
    return await decide(context, memberships, membership_id, approve=False)


@router.post("/seller/invitations", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    body: NewInvitation, context: SellerContextDep, memberships: MembershipsDep
) -> IssuedInvitationOut:
    issued = await memberships.invite(context, body.label, body.expires_in_days, body.member_days)
    summary = InvitationOut.of(issued.invitation)
    return IssuedInvitationOut(**summary.model_dump(), token=issued.token)


@router.get("/seller/invitations")
async def list_invitations(
    context: SellerContextDep, memberships: MembershipsDep, after: PageAfter, limit: PageSize = 50
) -> dict[str, Any]:
    return page_body(await memberships.invitations(context, limit, after), InvitationOut.of)


@router.post("/seller/invitations/{invitation_id}/revoke")
async def revoke_invitation(
    invitation_id: UUID, context: SellerContextDep, memberships: MembershipsDep
) -> InvitationOut:
    try:
        return InvitationOut.of(await memberships.revoke(context, invitation_id))
    except MembershipNotFoundError as error:
        raise NOT_FOUND from error


class InvitationPreview(BaseModel):
    store_id: UUID


@router.post("/invitations/preview")
async def preview_invitation(
    body: InvitationAcceptance, context: ContextDep, memberships: MembershipsDep
) -> InvitationPreview:
    try:
        return InvitationPreview(store_id=await memberships.preview(context, body.token))
    except InvalidInvitationError as error:
        raise ApiError(404, "invalid_invitation", "this invitation cannot be used") from error


@router.post("/invitations/accept")
async def accept_invitation(
    body: InvitationAcceptance, context: UserContextDep, memberships: MembershipsDep
) -> MembershipOut:
    try:
        return MembershipOut.of(await memberships.accept(context, body.token))
    except InvalidInvitationError as error:
        raise ApiError(404, "invalid_invitation", "this invitation cannot be used") from error
    except JoinRefusedError as error:
        raise ApiError(403, "join_refused", "you cannot join this store") from error
    except AlreadyMemberError as error:
        raise ApiError(409, "already_member", "you are already a member") from error
