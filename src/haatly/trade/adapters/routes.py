from collections.abc import Awaitable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from haatly.platform.public import ApiError, NulStripped, bounded, examples
from haatly.stores.public import SellerContextDep
from haatly.trade.app.trade import Trade
from haatly.trade.domain.model import (
    AlreadyConnectedError,
    BulkStatus,
    ConnectionStatus,
    InvalidTradeError,
    NotConnectedError,
    TradeNotFoundError,
    TradeStateError,
)

router = APIRouter(tags=["trade"])
NOT_FOUND = ApiError(status.HTTP_404_NOT_FOUND, "not_found", "not found")
Note = Annotated[str, NulStripped, StringConstraints(strip_whitespace=True, max_length=1000)]
Body = Annotated[str, NulStripped, bounded(2000)]


def trade_of(request: Request) -> Trade:
    trade: Trade = request.app.state.trade
    return trade


TradeDep = Annotated[Trade, Depends(trade_of)]


async def done[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except TradeNotFoundError as error:
        raise NOT_FOUND from error
    except NotConnectedError as error:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "not_connected", "connect with this store first"
        ) from error
    except AlreadyConnectedError as error:
        raise ApiError(
            status.HTTP_409_CONFLICT, "already_connected", "a connection already exists"
        ) from error
    except TradeStateError as error:
        raise ApiError(
            status.HTTP_409_CONFLICT, "wrong_state", "this cannot be done any more"
        ) from error
    except InvalidTradeError as error:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", f"check the {error.field}"
        ) from error


class Created(BaseModel):
    id: UUID


class ConnectIn(BaseModel):
    model_config = examples({"to_store_id": "{store_id}", "note": "We stock silk sarees"})
    to_store_id: UUID
    note: Annotated[str, NulStripped, StringConstraints(strip_whitespace=True, max_length=300)] = ""


class ConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    from_store_id: UUID
    to_store_id: UUID
    status: ConnectionStatus
    note: str
    created_at: datetime
    other_name: str
    other_slug: str


class PartnerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    slug: str
    kinds: list[str]
    city: str
    is_live: bool


class EnquiryIn(BaseModel):
    model_config = examples(
        {"to_store_id": "{store_id}", "subject": "Silk sarees", "body": "Rates for 50 pieces?"}
    )
    to_store_id: UUID
    subject: Annotated[str, NulStripped, bounded(200)]
    body: Body


class MessageIn(BaseModel):
    model_config = examples({"body": "Yes, 50 pieces at Rs 2,000 each"})
    body: Body


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    store_id: UUID
    body: str
    created_at: datetime


class EnquiryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    from_store_id: UUID
    to_store_id: UUID
    subject: str
    created_at: datetime
    updated_at: datetime
    other_name: str
    messages: list[MessageOut]


class TermsIn(BaseModel):
    model_config = examples({"price_paise": 200000, "min_quantity": 10})
    price_paise: Annotated[int, Field(gt=0, le=10**10)]
    min_quantity: Annotated[int, Field(ge=1, le=100_000)]


class TermsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    variant_id: UUID
    store_id: UUID
    product_id: UUID
    title: str
    label: str
    price_paise: int
    min_quantity: int


class BulkLineIn(BaseModel):
    variant_id: UUID
    quantity: Annotated[int, Field(ge=0, le=100_000)]


class BulkIn(BaseModel):
    model_config = examples(
        {
            "seller_store_id": "{store_id}",
            "lines": [{"variant_id": "{variant_id}", "quantity": 10}],
            "note": "Deliver by the 20th",
        }
    )
    seller_store_id: UUID
    lines: Annotated[list[BulkLineIn], Field(min_length=1, max_length=50)]
    note: Note = ""


class BulkLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    line_no: int
    variant_id: UUID
    title: str
    label: str
    quantity: int
    unit_paise: int


class BulkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    buyer_store_id: UUID
    seller_store_id: UUID
    status: BulkStatus
    total_paise: int
    note: str
    reply: str
    created_at: datetime
    other_name: str
    lines: list[BulkLineOut]


class MoveIn(BaseModel):
    model_config = examples({"reply": "Dispatched by lorry today", "total_paise": 950000})
    reply: Note = ""
    total_paise: Annotated[int, Field(ge=0, le=10**12)] | None = None


@router.get("/seller/trade/connections")
async def connections(context: SellerContextDep, trade: TradeDep) -> list[ConnectionOut]:
    return [ConnectionOut.model_validate(item) for item in await done(trade.connections(context))]


@router.post("/seller/trade/connections", status_code=status.HTTP_201_CREATED)
async def connect(body: ConnectIn, context: SellerContextDep, trade: TradeDep) -> Created:
    return Created(id=await done(trade.connect(context, body.to_store_id, body.note)))


@router.post(
    "/seller/trade/connections/{connection_id}/accept", status_code=status.HTTP_204_NO_CONTENT
)
async def accept(connection_id: UUID, context: SellerContextDep, trade: TradeDep) -> None:
    await done(trade.answer_connection(context, connection_id, accept=True))


@router.post(
    "/seller/trade/connections/{connection_id}/decline", status_code=status.HTTP_204_NO_CONTENT
)
async def decline(connection_id: UUID, context: SellerContextDep, trade: TradeDep) -> None:
    await done(trade.answer_connection(context, connection_id, accept=False))


@router.get("/seller/trade/enquiries")
async def enquiries(context: SellerContextDep, trade: TradeDep) -> list[EnquiryOut]:
    return [EnquiryOut.model_validate(item) for item in await done(trade.enquiries(context))]


@router.post("/seller/trade/enquiries", status_code=status.HTTP_201_CREATED)
async def ask(body: EnquiryIn, context: SellerContextDep, trade: TradeDep) -> Created:
    work = trade.ask(context, body.to_store_id, body.subject, body.body)
    return Created(id=await done(work))


@router.get("/seller/trade/enquiries/{enquiry_id}")
async def enquiry(enquiry_id: UUID, context: SellerContextDep, trade: TradeDep) -> EnquiryOut:
    return EnquiryOut.model_validate(await done(trade.enquiry(context, enquiry_id)))


@router.post(
    "/seller/trade/enquiries/{enquiry_id}/messages", status_code=status.HTTP_204_NO_CONTENT
)
async def reply(
    enquiry_id: UUID, body: MessageIn, context: SellerContextDep, trade: TradeDep
) -> None:
    await done(trade.reply(context, enquiry_id, body.body))


@router.get("/seller/wholesale")
async def my_terms(context: SellerContextDep, trade: TradeDep) -> list[TermsOut]:
    return [TermsOut.model_validate(item) for item in await done(trade.my_terms(context))]


@router.put("/seller/variants/{variant_id}/wholesale", status_code=status.HTTP_204_NO_CONTENT)
async def set_terms(
    variant_id: UUID, body: TermsIn, context: SellerContextDep, trade: TradeDep
) -> None:
    await done(trade.set_terms(context, variant_id, body.price_paise, body.min_quantity))


@router.delete("/seller/variants/{variant_id}/wholesale", status_code=status.HTTP_204_NO_CONTENT)
async def clear_terms(variant_id: UUID, context: SellerContextDep, trade: TradeDep) -> None:
    await done(trade.clear_terms(context, variant_id))


@router.get("/seller/trade/stores/{store_id}")
async def partner(store_id: UUID, context: SellerContextDep, trade: TradeDep) -> PartnerOut:
    return PartnerOut.model_validate(await done(trade.partner(context, store_id)))


@router.get("/seller/trade/stores/{store_id}/terms")
async def terms_of(store_id: UUID, context: SellerContextDep, trade: TradeDep) -> list[TermsOut]:
    found = await done(trade.terms_of(context, store_id))
    return [TermsOut.model_validate(item) for item in found]


@router.get("/seller/trade/orders")
async def orders(context: SellerContextDep, trade: TradeDep) -> list[BulkOut]:
    return [BulkOut.model_validate(item) for item in await done(trade.orders(context))]


@router.post("/seller/trade/orders", status_code=status.HTTP_201_CREATED)
async def place(body: BulkIn, context: SellerContextDep, trade: TradeDep) -> Created:
    wanted = [(line.variant_id, line.quantity) for line in body.lines]
    return Created(id=await done(trade.place(context, body.seller_store_id, wanted, body.note)))


async def move(
    order_id: UUID, body: MoveIn, context: SellerContextDep, trade: TradeDep, to: BulkStatus
) -> None:
    await done(trade.move(context, order_id, to, body.reply, body.total_paise))


def mover(to: BulkStatus) -> None:
    async def handler(
        bulk_order_id: UUID, body: MoveIn, context: SellerContextDep, trade: TradeDep
    ) -> None:
        await move(bulk_order_id, body, context, trade, to)

    handler.__name__ = f"bulk_{to.value}"
    router.add_api_route(
        f"/seller/trade/orders/{{bulk_order_id}}/{STEPS[to]}",
        handler,
        methods=["POST"],
        status_code=status.HTTP_204_NO_CONTENT,
    )


STEPS = {
    BulkStatus.QUOTED: "quote",
    BulkStatus.ACCEPTED: "accept",
    BulkStatus.DECLINED: "decline",
    BulkStatus.DISPATCHED: "dispatch",
    BulkStatus.COMPLETED: "complete",
    BulkStatus.CANCELLED: "cancel",
}
for step in STEPS:
    mover(step)
