from collections.abc import Sequence
from typing import Protocol, Self
from uuid import UUID

from haatly.platform.kernel import ActorRole, Clock, IdSource, TenantContext, UnitOfWork
from haatly.trade.domain.model import (
    BUYER_MOVES,
    SELLER_MOVES,
    AlreadyConnectedError,
    BulkOrder,
    BulkStatus,
    Connection,
    ConnectionStatus,
    Enquiry,
    InvalidTradeError,
    Message,
    NotConnectedError,
    Partner,
    Terms,
    TradeNotFoundError,
    TradeStateError,
    priced_bulk,
)


class ConnectionRepository(Protocol):
    async def of_store(self, store_id: UUID) -> Sequence[Connection]: ...

    async def between(self, one: UUID, other: UUID) -> Connection | None: ...

    async def add(self, connection: Connection) -> bool: ...

    async def answer(
        self, connection_id: UUID, status: ConnectionStatus, store_id: UUID
    ) -> bool: ...

    async def store_is_live(self, store_id: UUID) -> bool: ...

    async def partner(self, store_id: UUID) -> Partner | None: ...


class EnquiryRepository(Protocol):
    async def of_store(self, store_id: UUID) -> Sequence[Enquiry]: ...

    async def get(self, enquiry_id: UUID) -> Enquiry | None: ...

    async def add(self, enquiry: Enquiry, first: Message) -> None: ...

    async def reply(self, enquiry_id: UUID, message: Message) -> None: ...


class TermsRepository(Protocol):
    async def of_store(self, store_id: UUID) -> Sequence[Terms]: ...

    async def own_option(self, variant_id: UUID) -> tuple[UUID, str, str] | None: ...

    async def put(self, terms: Terms) -> None: ...

    async def remove(self, variant_id: UUID) -> None: ...


class BulkRepository(Protocol):
    async def of_store(self, store_id: UUID) -> Sequence[BulkOrder]: ...

    async def get(self, order_id: UUID) -> BulkOrder | None: ...

    async def add(self, order: BulkOrder) -> None: ...

    async def change(self, order_id: UUID, **values: object) -> None: ...


class TradeUnitOfWork(UnitOfWork, Protocol):
    @property
    def connections(self) -> ConnectionRepository: ...

    @property
    def enquiries(self) -> EnquiryRepository: ...

    @property
    def terms(self) -> TermsRepository: ...

    @property
    def orders(self) -> BulkRepository: ...

    async def __aenter__(self) -> Self: ...


class TradeUnitOfWorkFactory(Protocol):
    def __call__(self, context: TenantContext) -> TradeUnitOfWork: ...


def own_store(context: TenantContext) -> UUID:
    if context.role is not ActorRole.SELLER or context.store_id is None:
        raise TradeNotFoundError
    return context.store_id


def text_of(value: str, field_name: str, limit: int) -> str:
    cleaned = value.strip()
    if not 1 <= len(cleaned) <= limit:
        raise InvalidTradeError(field_name)
    return cleaned


class Trade:
    def __init__(self, uow_factory: TradeUnitOfWorkFactory, ids: IdSource, clock: Clock) -> None:
        self.uow_factory = uow_factory
        self.ids = ids
        self.clock = clock

    async def connections(self, context: TenantContext) -> list[Connection]:
        async with self.uow_factory(context) as uow:
            return list(await uow.connections.of_store(own_store(context)))

    async def partner(self, context: TenantContext, store_id: UUID) -> Partner:
        own_store(context)
        async with self.uow_factory(context) as uow:
            found = await uow.connections.partner(store_id)
        if found is None:
            raise TradeNotFoundError
        return found

    async def connect(self, context: TenantContext, to_store_id: UUID, note: str) -> UUID:
        mine = own_store(context)
        if to_store_id == mine:
            raise InvalidTradeError("store")
        connection = Connection(
            self.ids.new_id(),
            mine,
            to_store_id,
            ConnectionStatus.PENDING,
            note.strip()[:300],
            self.clock.now(),
        )
        async with self.uow_factory(context) as uow:
            if not await uow.connections.store_is_live(to_store_id):
                raise TradeNotFoundError
            if await uow.connections.between(mine, to_store_id) is not None:
                raise AlreadyConnectedError
            if not await uow.connections.add(connection):
                raise AlreadyConnectedError
        return connection.id

    async def answer_connection(
        self, context: TenantContext, connection_id: UUID, accept: bool
    ) -> None:
        mine = own_store(context)
        status = ConnectionStatus.ACCEPTED if accept else ConnectionStatus.DECLINED
        async with self.uow_factory(context) as uow:
            if not await uow.connections.answer(connection_id, status, mine):
                raise TradeStateError

    async def enquiries(self, context: TenantContext) -> list[Enquiry]:
        async with self.uow_factory(context) as uow:
            return list(await uow.enquiries.of_store(own_store(context)))

    async def enquiry(self, context: TenantContext, enquiry_id: UUID) -> Enquiry:
        own_store(context)
        async with self.uow_factory(context) as uow:
            found = await uow.enquiries.get(enquiry_id)
        if found is None:
            raise TradeNotFoundError
        return found

    async def ask(self, context: TenantContext, to_store_id: UUID, subject: str, body: str) -> UUID:
        mine = own_store(context)
        if to_store_id == mine:
            raise InvalidTradeError("store")
        now = self.clock.now()
        enquiry = Enquiry(
            self.ids.new_id(), mine, to_store_id, text_of(subject, "subject", 200), now, now
        )
        first = Message(self.ids.new_id(), mine, text_of(body, "message", 2000), now)
        async with self.uow_factory(context) as uow:
            if not await uow.connections.store_is_live(to_store_id):
                raise TradeNotFoundError
            await uow.enquiries.add(enquiry, first)
        return enquiry.id

    async def reply(self, context: TenantContext, enquiry_id: UUID, body: str) -> None:
        mine = own_store(context)
        message = Message(self.ids.new_id(), mine, text_of(body, "message", 2000), self.clock.now())
        async with self.uow_factory(context) as uow:
            if await uow.enquiries.get(enquiry_id) is None:
                raise TradeNotFoundError
            await uow.enquiries.reply(enquiry_id, message)

    async def my_terms(self, context: TenantContext) -> list[Terms]:
        async with self.uow_factory(context) as uow:
            return list(await uow.terms.of_store(own_store(context)))

    async def terms_of(self, context: TenantContext, store_id: UUID) -> list[Terms]:
        mine = own_store(context)
        async with self.uow_factory(context) as uow:
            if store_id != mine:
                linked = await uow.connections.between(mine, store_id)
                if linked is None or linked.status is not ConnectionStatus.ACCEPTED:
                    raise NotConnectedError
            return list(await uow.terms.of_store(store_id))

    async def set_terms(
        self, context: TenantContext, variant_id: UUID, price_paise: int, min_quantity: int
    ) -> None:
        mine = own_store(context)
        if price_paise <= 0:
            raise InvalidTradeError("price")
        if not 1 <= min_quantity <= 100_000:
            raise InvalidTradeError("minimum")
        async with self.uow_factory(context) as uow:
            option = await uow.terms.own_option(variant_id)
            if option is None:
                raise TradeNotFoundError
            product_id, title, label = option
            terms = Terms(variant_id, mine, product_id, title, label, price_paise, min_quantity)
            await uow.terms.put(terms)

    async def clear_terms(self, context: TenantContext, variant_id: UUID) -> None:
        own_store(context)
        async with self.uow_factory(context) as uow:
            await uow.terms.remove(variant_id)

    async def orders(self, context: TenantContext) -> list[BulkOrder]:
        async with self.uow_factory(context) as uow:
            return list(await uow.orders.of_store(own_store(context)))

    async def place(
        self,
        context: TenantContext,
        seller_store_id: UUID,
        wanted: list[tuple[UUID, int]],
        note: str,
    ) -> UUID:
        mine = own_store(context)
        now = self.clock.now()
        async with self.uow_factory(context) as uow:
            linked = await uow.connections.between(mine, seller_store_id)
            if linked is None or linked.status is not ConnectionStatus.ACCEPTED:
                raise NotConnectedError
            offered = {
                terms.variant_id: terms for terms in await uow.terms.of_store(seller_store_id)
            }
            lines = priced_bulk(wanted, offered, seller_store_id)
            order = BulkOrder(
                self.ids.new_id(),
                mine,
                seller_store_id,
                BulkStatus.REQUESTED,
                sum(line.quantity * line.unit_paise for line in lines),
                note.strip()[:1000],
                "",
                now,
                now,
                lines,
            )
            await uow.orders.add(order)
        return order.id

    async def move(
        self,
        context: TenantContext,
        order_id: UUID,
        status: BulkStatus,
        reply: str = "",
        total_paise: int | None = None,
    ) -> None:
        mine = own_store(context)
        async with self.uow_factory(context) as uow:
            order = await uow.orders.get(order_id)
            if order is None:
                raise TradeNotFoundError
            if mine == order.seller_store_id:
                allowed = SELLER_MOVES.get(order.status, set())
            else:
                allowed = BUYER_MOVES.get(order.status, set())
            if status not in allowed:
                raise TradeStateError
            values: dict[str, object] = {"status": status.value, "updated_at": self.clock.now()}
            if mine == order.seller_store_id and reply.strip():
                values["reply"] = reply.strip()[:1000]
            if status is BulkStatus.QUOTED:
                if total_paise is None or total_paise < 0:
                    raise InvalidTradeError("total")
                values["total_paise"] = total_paise
            await uow.orders.change(order_id, **values)
