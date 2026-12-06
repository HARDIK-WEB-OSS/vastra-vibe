from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

from sqlalchemy import Row, Table, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from haatly.engagement.adapters.tables import (
    pickup_lines,
    pickup_orders,
    product_requests,
    stores,
    visits,
)
from haatly.engagement.domain.model import (
    PickupLine,
    PickupOrder,
    PickupStatus,
    PricedOption,
    ProductRequest,
    ReplyKind,
    RequestStatus,
    Visit,
    VisitStatus,
)

LIST_LIMIT = 200
IS_MEMBER = text("""
SELECT EXISTS (
    SELECT 1 FROM membership.my_active_memberships WHERE store_id = :store_id
) AND stores.is_live(:store_id)
""")
STORE_NAMES = text("SELECT id, name FROM stores.directory WHERE id = ANY(:ids)")
OPTIONS = text("""
SELECT v.variant_id, v.product_id, v.store_id, p.title, v.label, v.price_paise
FROM catalog.storefront_variants AS v
JOIN catalog.products AS p ON p.id = v.product_id AND p.store_id = v.store_id
WHERE v.variant_id = ANY(:ids)
""")


def named_as[T: (ProductRequest, Visit, PickupOrder)](item: T, name: str) -> T:
    return replace(item, store_name=name)


def request_from(row: Row[Any]) -> ProductRequest:
    return ProductRequest(
        id=row.id,
        store_id=row.store_id,
        user_id=row.user_id,
        what=row.what,
        details=row.details,
        size=row.size,
        colour=row.colour,
        quantity=row.quantity,
        budget_paise=row.budget_paise,
        status=RequestStatus(row.status),
        reply_kind=None if row.reply_kind is None else ReplyKind(row.reply_kind),
        reply_text=row.reply_text,
        quote_paise=row.quote_paise,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def visit_from(row: Row[Any]) -> Visit:
    return Visit(
        id=row.id,
        store_id=row.store_id,
        user_id=row.user_id,
        starts_at=row.starts_at,
        party_size=row.party_size,
        note=row.note,
        status=VisitStatus(row.status),
        reply=row.reply,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def order_from(row: Row[Any], lines: tuple[PickupLine, ...]) -> PickupOrder:
    return PickupOrder(
        id=row.id,
        store_id=row.store_id,
        user_id=row.user_id,
        status=PickupStatus(row.status),
        total_paise=row.total_paise,
        note=row.note,
        reply=row.reply,
        cancelled_by=row.cancelled_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        lines=lines,
    )


def line_from(row: Row[Any]) -> PickupLine:
    return PickupLine(
        row.line_no,
        row.variant_id,
        row.product_id,
        row.title,
        row.label,
        row.quantity,
        row.unit_paise,
    )


class Rows:
    table: Table

    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection

    async def fetch(self, *conditions: Any) -> Sequence[Row[Any]]:
        statement = (
            select(self.table, stores.c.name.label("store_name"))
            .join(stores, stores.c.id == self.table.c.store_id, isouter=True)
            .where(*conditions)
            .order_by(self.table.c.created_at.desc(), self.table.c.id)
            .limit(LIST_LIMIT)
        )
        return list(await self.connection.execute(statement))

    async def names(self, store_ids: set[UUID]) -> dict[UUID, str]:
        if not store_ids:
            return {}
        rows = await self.connection.execute(STORE_NAMES, {"ids": list(store_ids)})
        return {row.id: row.name for row in rows}

    async def change(self, row_id: UUID, **values: object) -> None:
        statement = update(self.table).where(self.table.c.id == row_id).values(**values)
        await self.connection.execute(statement)


class SqlMemberGate:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection

    async def is_member(self, store_id: UUID) -> bool:
        return bool((await self.connection.execute(IS_MEMBER, {"store_id": store_id})).scalar())


class SqlRequestRepository(Rows):
    table = product_requests

    async def add(self, request: ProductRequest) -> None:
        values = {
            key: value.value if isinstance(value, RequestStatus | ReplyKind) else value
            for key, value in vars(request).items()
            if key != "store_name"
        }
        await self.connection.execute(insert(product_requests).values(**values))

    async def named(self, rows: Sequence[Row[Any]]) -> list[ProductRequest]:
        names = await self.names({row.store_id for row in rows})
        return [
            named_as(request_from(row), row.store_name or names.get(row.store_id, ""))
            for row in rows
        ]

    async def get(self, request_id: UUID) -> ProductRequest | None:
        rows = await self.named(await self.fetch(product_requests.c.id == request_id))
        return rows[0] if rows else None

    async def of_user(self, user_id: UUID) -> Sequence[ProductRequest]:
        return await self.named(await self.fetch(product_requests.c.user_id == user_id))

    async def of_store(self, store_id: UUID) -> Sequence[ProductRequest]:
        return await self.named(await self.fetch(product_requests.c.store_id == store_id))


class SqlVisitRepository(Rows):
    table = visits

    async def add(self, visit: Visit) -> None:
        values = {
            key: value.value if isinstance(value, VisitStatus) else value
            for key, value in vars(visit).items()
            if key != "store_name"
        }
        await self.connection.execute(insert(visits).values(**values))

    async def named(self, rows: Sequence[Row[Any]]) -> list[Visit]:
        names = await self.names({row.store_id for row in rows})
        return [
            named_as(visit_from(row), row.store_name or names.get(row.store_id, "")) for row in rows
        ]

    async def get(self, visit_id: UUID) -> Visit | None:
        rows = await self.named(await self.fetch(visits.c.id == visit_id))
        return rows[0] if rows else None

    async def of_user(self, user_id: UUID) -> Sequence[Visit]:
        return await self.named(await self.fetch(visits.c.user_id == user_id))

    async def of_store(self, store_id: UUID) -> Sequence[Visit]:
        return await self.named(await self.fetch(visits.c.store_id == store_id))


class SqlPickupRepository(Rows):
    table = pickup_orders

    async def options(self, variant_ids: Sequence[UUID]) -> dict[UUID, PricedOption]:
        rows = await self.connection.execute(OPTIONS, {"ids": list(variant_ids)})
        return {
            row.variant_id: PricedOption(
                row.variant_id, row.product_id, row.store_id, row.title, row.label, row.price_paise
            )
            for row in rows
        }

    async def add(self, order: PickupOrder) -> None:
        await self.connection.execute(
            insert(pickup_orders).values(
                id=order.id,
                store_id=order.store_id,
                user_id=order.user_id,
                status=order.status.value,
                total_paise=order.total_paise,
                note=order.note,
                reply=order.reply,
                cancelled_by=order.cancelled_by,
                created_at=order.created_at,
                updated_at=order.updated_at,
            )
        )
        await self.connection.execute(
            insert(pickup_lines),
            [
                {
                    "order_id": order.id,
                    "store_id": order.store_id,
                    "user_id": order.user_id,
                    "line_no": line.line_no,
                    "variant_id": line.variant_id,
                    "product_id": line.product_id,
                    "title": line.title,
                    "label": line.label,
                    "quantity": line.quantity,
                    "unit_paise": line.unit_paise,
                }
                for line in order.lines
            ],
        )

    async def with_lines(self, rows: Sequence[Row[Any]]) -> list[PickupOrder]:
        if not rows:
            return []
        statement = (
            select(pickup_lines)
            .where(pickup_lines.c.order_id.in_([row.id for row in rows]))
            .order_by(pickup_lines.c.order_id, pickup_lines.c.line_no)
        )
        grouped: dict[UUID, list[PickupLine]] = {}
        for line in await self.connection.execute(statement):
            grouped.setdefault(line.order_id, []).append(line_from(line))
        names = await self.names({row.store_id for row in rows})
        return [
            named_as(
                order_from(row, tuple(grouped.get(row.id, []))),
                row.store_name or names.get(row.store_id, ""),
            )
            for row in rows
        ]

    async def get(self, order_id: UUID) -> PickupOrder | None:
        found = await self.with_lines(await self.fetch(pickup_orders.c.id == order_id))
        return found[0] if found else None

    async def of_user(self, user_id: UUID) -> Sequence[PickupOrder]:
        return await self.with_lines(await self.fetch(pickup_orders.c.user_id == user_id))

    async def of_store(self, store_id: UUID) -> Sequence[PickupOrder]:
        return await self.with_lines(await self.fetch(pickup_orders.c.store_id == store_id))
