from collections.abc import Awaitable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from haatly.engagement.app.engagement import Engagement
from haatly.engagement.domain.model import (
    EngagementNotFoundError,
    InvalidEngagementError,
    NotMemberError,
    PickupStatus,
    ReplyKind,
    RequestDraft,
    RequestStatus,
    TransitionError,
    VisitStatus,
)
from haatly.platform.public import ApiError, NulStripped, bounded, examples
from haatly.stores.public import SellerContextDep, UserContextDep

router = APIRouter(tags=["engagement"])
NOT_FOUND = ApiError(status.HTTP_404_NOT_FOUND, "not_found", "not found")


def optional_text(max_length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, max_length=max_length)


Note = Annotated[str, NulStripped, optional_text(500)]
Long = Annotated[str, NulStripped, optional_text(1000)]


def engagement_of(request: Request) -> Engagement:
    engagement: Engagement = request.app.state.engagement
    return engagement


EngagementDep = Annotated[Engagement, Depends(engagement_of)]


async def done[T](work: Awaitable[T]) -> T:
    try:
        result = await work
    except EngagementNotFoundError as error:
        raise NOT_FOUND from error
    except NotMemberError as error:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "members_only", "join this store first"
        ) from error
    except TransitionError as error:
        raise ApiError(
            status.HTTP_409_CONFLICT, "wrong_state", "this cannot be done any more"
        ) from error
    except InvalidEngagementError as error:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", f"check the {error.field}"
        ) from error
    return result


class Created(BaseModel):
    id: UUID


class RequestIn(BaseModel):
    model_config = examples(
        {"what": "Red Kanjivaram silk saree", "quantity": 1, "budget_paise": 1500000}
    )
    what: Annotated[str, NulStripped, bounded(200)]
    details: Long = ""
    size: Annotated[str, NulStripped, optional_text(20)] = ""
    colour: Annotated[str, NulStripped, optional_text(40)] = ""
    quantity: Annotated[int, Field(ge=1, le=1000)] = 1
    budget_paise: Annotated[int, Field(ge=0, le=10**10)] | None = None


class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    store_id: UUID
    store_name: str
    what: str
    details: str
    size: str
    colour: str
    quantity: int
    budget_paise: int | None
    status: RequestStatus
    reply_kind: ReplyKind | None
    reply_text: str
    quote_paise: int | None
    created_at: datetime
    updated_at: datetime


class AnswerIn(BaseModel):
    model_config = examples(
        {"kind": "quote", "text": "In stock, come and see it", "quote_paise": 1450000}
    )
    kind: ReplyKind
    text: Long = ""
    quote_paise: Annotated[int, Field(ge=0, le=10**10)] | None = None


class VisitIn(BaseModel):
    model_config = examples(
        {"starts_at": "2030-01-15T11:00:00+05:30", "party_size": 2, "note": "Bridal sarees"}
    )
    starts_at: AwareDatetime
    party_size: Annotated[int, Field(ge=1, le=20)] = 1
    note: Note = ""


class VisitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    store_id: UUID
    store_name: str
    starts_at: datetime
    party_size: int
    note: str
    status: VisitStatus
    reply: str
    created_at: datetime


class VisitAnswerIn(BaseModel):
    model_config = examples({"reply": "See you then"})
    reply: Note = ""
    starts_at: AwareDatetime | None = None


class PickupLineIn(BaseModel):
    variant_id: UUID
    quantity: Annotated[int, Field(ge=1, le=100)] = 1


class PickupIn(BaseModel):
    model_config = examples(
        {"lines": [{"variant_id": "{variant_id}", "quantity": 1}], "note": "Saturday morning"}
    )
    lines: Annotated[list[PickupLineIn], Field(min_length=1, max_length=20)]
    note: Note = ""


class PickupLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    line_no: int
    variant_id: UUID
    product_id: UUID
    title: str
    label: str
    quantity: int
    unit_paise: int


class PickupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    store_id: UUID
    store_name: str
    status: PickupStatus
    total_paise: int
    note: str
    reply: str
    cancelled_by: str | None
    created_at: datetime
    lines: list[PickupLineOut]


class ReplyIn(BaseModel):
    model_config = examples({"reply": "Ready after 4 pm"})
    reply: Note = ""


class CountsOut(BaseModel):
    requests: int
    visits: int
    pickups: int


@router.post("/stores/{store_id}/requests", status_code=status.HTTP_201_CREATED)
async def ask(
    store_id: UUID, body: RequestIn, context: UserContextDep, engagement: EngagementDep
) -> Created:
    draft = RequestDraft(
        body.what.strip(),
        body.details,
        body.size,
        body.colour,
        body.quantity,
        body.budget_paise,
    )
    return Created(id=await done(engagement.ask(context, store_id, draft)))


@router.get("/me/requests")
async def my_requests(context: UserContextDep, engagement: EngagementDep) -> list[RequestOut]:
    found = await done(engagement.my_requests(context))
    return [RequestOut.model_validate(item) for item in found]


@router.post("/me/requests/{request_id}/withdraw", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw(request_id: UUID, context: UserContextDep, engagement: EngagementDep) -> None:
    await done(engagement.withdraw(context, request_id))


@router.get("/seller/requests")
async def store_requests(context: SellerContextDep, engagement: EngagementDep) -> list[RequestOut]:
    found = await done(engagement.store_requests(context))
    return [RequestOut.model_validate(item) for item in found]


@router.post("/seller/requests/{request_id}/answer", status_code=status.HTTP_204_NO_CONTENT)
async def answer(
    request_id: UUID, body: AnswerIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await done(engagement.answer(context, request_id, body.kind, body.text, body.quote_paise))


@router.post("/seller/requests/{request_id}/close", status_code=status.HTTP_204_NO_CONTENT)
async def close(request_id: UUID, context: SellerContextDep, engagement: EngagementDep) -> None:
    await done(engagement.close(context, request_id))


@router.post("/stores/{store_id}/visits", status_code=status.HTTP_201_CREATED)
async def book(
    store_id: UUID, body: VisitIn, context: UserContextDep, engagement: EngagementDep
) -> Created:
    work = engagement.book(context, store_id, body.starts_at, body.party_size, body.note)
    return Created(id=await done(work))


@router.get("/me/visits")
async def my_visits(context: UserContextDep, engagement: EngagementDep) -> list[VisitOut]:
    return [VisitOut.model_validate(item) for item in await done(engagement.my_visits(context))]


@router.post("/me/visits/{visit_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_visit(visit_id: UUID, context: UserContextDep, engagement: EngagementDep) -> None:
    await done(engagement.cancel_visit(context, visit_id))


@router.post("/me/visits/{visit_id}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_time(visit_id: UUID, context: UserContextDep, engagement: EngagementDep) -> None:
    await done(engagement.accept_time(context, visit_id))


@router.get("/seller/visits")
async def store_visits(context: SellerContextDep, engagement: EngagementDep) -> list[VisitOut]:
    found = await done(engagement.store_visits(context))
    return [VisitOut.model_validate(item) for item in found]


async def answer_visit(
    visit_id: UUID,
    body: VisitAnswerIn,
    context: SellerContextDep,
    engagement: EngagementDep,
    outcome: VisitStatus,
) -> None:
    work = engagement.answer_visit(context, visit_id, outcome, body.reply, body.starts_at)
    await done(work)


@router.post("/seller/visits/{visit_id}/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_visit(
    visit_id: UUID, body: VisitAnswerIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await answer_visit(visit_id, body, context, engagement, VisitStatus.CONFIRMED)


@router.post("/seller/visits/{visit_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
async def decline_visit(
    visit_id: UUID, body: VisitAnswerIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await answer_visit(visit_id, body, context, engagement, VisitStatus.DECLINED)


@router.post("/seller/visits/{visit_id}/suggest", status_code=status.HTTP_204_NO_CONTENT)
async def suggest_visit(
    visit_id: UUID, body: VisitAnswerIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await answer_visit(visit_id, body, context, engagement, VisitStatus.RESCHEDULED)


@router.post("/stores/{store_id}/pickups", status_code=status.HTTP_201_CREATED)
async def place(
    store_id: UUID, body: PickupIn, context: UserContextDep, engagement: EngagementDep
) -> Created:
    wanted = [(line.variant_id, line.quantity) for line in body.lines]
    return Created(id=await done(engagement.place(context, store_id, wanted, body.note)))


@router.get("/me/pickups")
async def my_pickups(context: UserContextDep, engagement: EngagementDep) -> list[PickupOut]:
    return [PickupOut.model_validate(item) for item in await done(engagement.my_pickups(context))]


@router.post("/me/pickups/{pickup_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_pickup(
    pickup_id: UUID, context: UserContextDep, engagement: EngagementDep
) -> None:
    await done(engagement.cancel_pickup(context, pickup_id))


@router.get("/seller/pickups")
async def store_pickups(context: SellerContextDep, engagement: EngagementDep) -> list[PickupOut]:
    found = await done(engagement.store_pickups(context))
    return [PickupOut.model_validate(item) for item in found]


async def advance(
    pickup_id: UUID,
    body: ReplyIn,
    context: SellerContextDep,
    engagement: EngagementDep,
    outcome: PickupStatus,
) -> None:
    await done(engagement.advance(context, pickup_id, outcome, body.reply))


@router.post("/seller/pickups/{pickup_id}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_pickup(
    pickup_id: UUID, body: ReplyIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await advance(pickup_id, body, context, engagement, PickupStatus.ACCEPTED)


@router.post("/seller/pickups/{pickup_id}/ready", status_code=status.HTTP_204_NO_CONTENT)
async def ready_pickup(
    pickup_id: UUID, body: ReplyIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await advance(pickup_id, body, context, engagement, PickupStatus.READY)


@router.post("/seller/pickups/{pickup_id}/collected", status_code=status.HTTP_204_NO_CONTENT)
async def collected_pickup(
    pickup_id: UUID, body: ReplyIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await advance(pickup_id, body, context, engagement, PickupStatus.COLLECTED)


@router.post("/seller/pickups/{pickup_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def store_cancel_pickup(
    pickup_id: UUID, body: ReplyIn, context: SellerContextDep, engagement: EngagementDep
) -> None:
    await advance(pickup_id, body, context, engagement, PickupStatus.CANCELLED)


@router.get("/seller/attention")
async def attention(context: SellerContextDep, engagement: EngagementDep) -> CountsOut:
    return CountsOut(**await done(engagement.counts(context)))
