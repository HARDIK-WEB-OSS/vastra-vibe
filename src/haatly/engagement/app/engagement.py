from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, Self
from uuid import UUID

from haatly.engagement.domain.model import (
    SELLER_PICKUP_MOVES,
    SELLER_VISIT_MOVES,
    EngagementNotFoundError,
    InvalidEngagementError,
    NotMemberError,
    PickupOrder,
    PickupStatus,
    PricedOption,
    ProductRequest,
    ReplyKind,
    RequestDraft,
    RequestStatus,
    TransitionError,
    Visit,
    VisitStatus,
    check_visit_time,
    priced_lines,
)
from haatly.platform.kernel import ActorRole, Clock, IdSource, TenantContext, UnitOfWork


class MemberGate(Protocol):
    async def is_member(self, store_id: UUID) -> bool: ...


class RequestRepository(Protocol):
    async def add(self, request: ProductRequest) -> None: ...

    async def get(self, request_id: UUID) -> ProductRequest | None: ...

    async def of_user(self, user_id: UUID) -> Sequence[ProductRequest]: ...

    async def of_store(self, store_id: UUID) -> Sequence[ProductRequest]: ...

    async def change(self, row_id: UUID, **values: object) -> None: ...


class VisitRepository(Protocol):
    async def add(self, visit: Visit) -> None: ...

    async def get(self, visit_id: UUID) -> Visit | None: ...

    async def of_user(self, user_id: UUID) -> Sequence[Visit]: ...

    async def of_store(self, store_id: UUID) -> Sequence[Visit]: ...

    async def change(self, row_id: UUID, **values: object) -> None: ...


class PickupRepository(Protocol):
    async def options(self, variant_ids: Sequence[UUID]) -> dict[UUID, PricedOption]: ...

    async def add(self, order: PickupOrder) -> None: ...

    async def get(self, order_id: UUID) -> PickupOrder | None: ...

    async def of_user(self, user_id: UUID) -> Sequence[PickupOrder]: ...

    async def of_store(self, store_id: UUID) -> Sequence[PickupOrder]: ...

    async def change(self, row_id: UUID, **values: object) -> None: ...


class EngagementUnitOfWork(UnitOfWork, Protocol):
    @property
    def gate(self) -> MemberGate: ...

    @property
    def requests(self) -> RequestRepository: ...

    @property
    def visits(self) -> VisitRepository: ...

    @property
    def pickups(self) -> PickupRepository: ...

    async def __aenter__(self) -> Self: ...


class EngagementUnitOfWorkFactory(Protocol):
    def __call__(self, context: TenantContext) -> EngagementUnitOfWork: ...


def buyer(context: TenantContext) -> UUID:
    if context.user_id is None:
        raise EngagementNotFoundError
    return context.user_id


def seller(context: TenantContext) -> UUID:
    if context.role is not ActorRole.SELLER or context.store_id is None:
        raise EngagementNotFoundError
    return context.store_id


def mine[T: (ProductRequest, Visit, PickupOrder)](item: T | None, user_id: UUID) -> T:
    if item is None or item.user_id != user_id:
        raise EngagementNotFoundError
    return item


def ours[T: (ProductRequest, Visit, PickupOrder)](item: T | None, store_id: UUID) -> T:
    if item is None or item.store_id != store_id:
        raise EngagementNotFoundError
    return item


class Engagement:
    def __init__(self, uow_factory: EngagementUnitOfWorkFactory, ids: IdSource, clock: Clock):
        self.uow_factory = uow_factory
        self.ids = ids
        self.clock = clock

    async def must_be_member(self, uow: EngagementUnitOfWork, store_id: UUID) -> None:
        if not await uow.gate.is_member(store_id):
            raise NotMemberError

    async def ask(self, context: TenantContext, store_id: UUID, draft: RequestDraft) -> UUID:
        user_id = buyer(context)
        draft = draft.checked()
        now = self.clock.now()
        request = ProductRequest(
            self.ids.new_id(),
            store_id,
            user_id,
            draft.what,
            draft.details,
            draft.size,
            draft.colour,
            draft.quantity,
            draft.budget_paise,
            RequestStatus.OPEN,
            None,
            "",
            None,
            now,
            now,
        )
        async with self.uow_factory(context) as uow:
            await self.must_be_member(uow, store_id)
            await uow.requests.add(request)
        return request.id

    async def my_requests(self, context: TenantContext) -> list[ProductRequest]:
        async with self.uow_factory(context) as uow:
            return list(await uow.requests.of_user(buyer(context)))

    async def store_requests(self, context: TenantContext) -> list[ProductRequest]:
        async with self.uow_factory(context) as uow:
            return list(await uow.requests.of_store(seller(context)))

    async def withdraw(self, context: TenantContext, request_id: UUID) -> None:
        async with self.uow_factory(context) as uow:
            request = mine(await uow.requests.get(request_id), buyer(context))
            if request.status not in {RequestStatus.OPEN, RequestStatus.ANSWERED}:
                raise TransitionError
            await uow.requests.change(
                request_id, status=RequestStatus.WITHDRAWN.value, updated_at=self.clock.now()
            )

    async def answer(
        self,
        context: TenantContext,
        request_id: UUID,
        kind: ReplyKind,
        text: str,
        quote_paise: int | None,
    ) -> None:
        if quote_paise is not None and quote_paise < 0:
            raise InvalidEngagementError("quote")
        if not text and kind is not ReplyKind.UNAVAILABLE and quote_paise is None:
            raise InvalidEngagementError("reply")
        async with self.uow_factory(context) as uow:
            request = ours(await uow.requests.get(request_id), seller(context))
            if request.status in {RequestStatus.CLOSED, RequestStatus.WITHDRAWN}:
                raise TransitionError
            await uow.requests.change(
                request_id,
                status=RequestStatus.ANSWERED.value,
                reply_kind=kind.value,
                reply_text=text,
                quote_paise=quote_paise,
                updated_at=self.clock.now(),
            )

    async def close(self, context: TenantContext, request_id: UUID) -> None:
        async with self.uow_factory(context) as uow:
            request = ours(await uow.requests.get(request_id), seller(context))
            if request.status in {RequestStatus.CLOSED, RequestStatus.WITHDRAWN}:
                raise TransitionError
            await uow.requests.change(
                request_id, status=RequestStatus.CLOSED.value, updated_at=self.clock.now()
            )

    async def book(
        self,
        context: TenantContext,
        store_id: UUID,
        starts_at: datetime,
        party_size: int,
        note: str,
    ) -> UUID:
        user_id = buyer(context)
        now = self.clock.now()
        check_visit_time(starts_at, now)
        if not 1 <= party_size <= 20:
            raise InvalidEngagementError("party")
        visit = Visit(
            self.ids.new_id(),
            store_id,
            user_id,
            starts_at,
            party_size,
            note,
            VisitStatus.REQUESTED,
            "",
            now,
            now,
        )
        async with self.uow_factory(context) as uow:
            await self.must_be_member(uow, store_id)
            await uow.visits.add(visit)
        return visit.id

    async def my_visits(self, context: TenantContext) -> list[Visit]:
        async with self.uow_factory(context) as uow:
            return list(await uow.visits.of_user(buyer(context)))

    async def store_visits(self, context: TenantContext) -> list[Visit]:
        async with self.uow_factory(context) as uow:
            return list(await uow.visits.of_store(seller(context)))

    async def cancel_visit(self, context: TenantContext, visit_id: UUID) -> None:
        async with self.uow_factory(context) as uow:
            visit = mine(await uow.visits.get(visit_id), buyer(context))
            if visit.status in {VisitStatus.DECLINED, VisitStatus.CANCELLED}:
                raise TransitionError
            await uow.visits.change(
                visit_id, status=VisitStatus.CANCELLED.value, updated_at=self.clock.now()
            )

    async def accept_time(self, context: TenantContext, visit_id: UUID) -> None:
        async with self.uow_factory(context) as uow:
            visit = mine(await uow.visits.get(visit_id), buyer(context))
            if visit.status is not VisitStatus.RESCHEDULED:
                raise TransitionError
            await uow.visits.change(
                visit_id, status=VisitStatus.CONFIRMED.value, updated_at=self.clock.now()
            )

    async def answer_visit(
        self,
        context: TenantContext,
        visit_id: UUID,
        status: VisitStatus,
        reply: str,
        starts_at: datetime | None = None,
    ) -> None:
        values: dict[str, object] = {"status": status.value, "reply": reply}
        if status is VisitStatus.RESCHEDULED:
            if starts_at is None:
                raise InvalidEngagementError("time")
            values["starts_at"] = check_visit_time(starts_at, self.clock.now())
        async with self.uow_factory(context) as uow:
            visit = ours(await uow.visits.get(visit_id), seller(context))
            if status not in SELLER_VISIT_MOVES.get(visit.status, set()):
                raise TransitionError
            await uow.visits.change(visit_id, updated_at=self.clock.now(), **values)

    async def place(
        self,
        context: TenantContext,
        store_id: UUID,
        wanted: list[tuple[UUID, int]],
        note: str,
    ) -> UUID:
        user_id = buyer(context)
        now = self.clock.now()
        async with self.uow_factory(context) as uow:
            await self.must_be_member(uow, store_id)
            options = await uow.pickups.options([variant_id for variant_id, _ in wanted])
            lines = priced_lines(wanted, options, store_id)
            order = PickupOrder(
                self.ids.new_id(),
                store_id,
                user_id,
                PickupStatus.PLACED,
                sum(line.total_paise for line in lines),
                note,
                "",
                None,
                now,
                now,
                lines,
            )
            await uow.pickups.add(order)
        return order.id

    async def my_pickups(self, context: TenantContext) -> list[PickupOrder]:
        async with self.uow_factory(context) as uow:
            return list(await uow.pickups.of_user(buyer(context)))

    async def store_pickups(self, context: TenantContext) -> list[PickupOrder]:
        async with self.uow_factory(context) as uow:
            return list(await uow.pickups.of_store(seller(context)))

    async def cancel_pickup(self, context: TenantContext, order_id: UUID) -> None:
        async with self.uow_factory(context) as uow:
            order = mine(await uow.pickups.get(order_id), buyer(context))
            if order.status is not PickupStatus.PLACED:
                raise TransitionError
            await uow.pickups.change(
                order_id,
                status=PickupStatus.CANCELLED.value,
                cancelled_by="buyer",
                updated_at=self.clock.now(),
            )

    async def advance(
        self, context: TenantContext, order_id: UUID, status: PickupStatus, reply: str
    ) -> None:
        async with self.uow_factory(context) as uow:
            order = ours(await uow.pickups.get(order_id), seller(context))
            if status not in SELLER_PICKUP_MOVES.get(order.status, set()):
                raise TransitionError
            values: dict[str, object] = {"status": status.value, "updated_at": self.clock.now()}
            if reply:
                values["reply"] = reply
            if status is PickupStatus.CANCELLED:
                values["cancelled_by"] = "store"
            await uow.pickups.change(order_id, **values)

    async def counts(self, context: TenantContext) -> dict[str, int]:
        store_id = seller(context)
        async with self.uow_factory(context) as uow:
            requests = await uow.requests.of_store(store_id)
            visits = await uow.visits.of_store(store_id)
            pickups = await uow.pickups.of_store(store_id)
        return {
            "requests": sum(r.status is RequestStatus.OPEN for r in requests),
            "visits": sum(v.status is VisitStatus.REQUESTED for v in visits),
            "pickups": sum(
                p.status in {PickupStatus.PLACED, PickupStatus.ACCEPTED} for p in pickups
            ),
        }
