from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from haatly.trade.adapters.tables import (
    bulk_lines,
    bulk_orders,
    connections,
    enquiries,
    enquiry_messages,
    wholesale_terms,
)
from haatly.trade.domain.model import (
    BulkLine,
    BulkOrder,
    BulkStatus,
    Connection,
    ConnectionStatus,
    Enquiry,
    Message,
    Partner,
    Terms,
)

PARTNERS = text("SELECT id, name, slug, kinds, city, is_live FROM trade.partners(:ids)")
IS_LIVE = text("SELECT stores.is_live(:store_id)")
CONNECTIONS = text("""
SELECT id, from_store_id, to_store_id, status, note, created_at FROM trade.connections
WHERE from_store_id = :store_id OR to_store_id = :store_id
ORDER BY created_at DESC LIMIT 500
""")
BETWEEN = text("""
SELECT id, from_store_id, to_store_id, status, note, created_at FROM trade.connections
WHERE (from_store_id = :one AND to_store_id = :other)
   OR (from_store_id = :other AND to_store_id = :one)
""")
ANSWER = text("""
UPDATE trade.connections SET status = :status, updated_at = now()
WHERE id = :id AND to_store_id = :store_id AND status = 'pending'
RETURNING id
""")
ENQUIRIES = text("""
SELECT id, from_store_id, to_store_id, subject, created_at, updated_at FROM trade.enquiries
WHERE from_store_id = :store_id OR to_store_id = :store_id
ORDER BY updated_at DESC LIMIT 200
""")
ENQUIRY = text("""
SELECT id, from_store_id, to_store_id, subject, created_at, updated_at FROM trade.enquiries
WHERE id = :id
""")
MESSAGES = text("""
SELECT id, store_id, body, created_at FROM trade.enquiry_messages
WHERE enquiry_id = :id ORDER BY created_at, id
""")
TOUCH = text("UPDATE trade.enquiries SET updated_at = :now WHERE id = :id")
TERMS = text("""
SELECT variant_id, store_id, product_id, title, label, price_paise, min_quantity
FROM trade.wholesale_terms WHERE store_id = :store_id ORDER BY title, label
""")
OWN_OPTION = text("""
SELECT v.product_id, p.title, v.label
FROM catalog.variants AS v
JOIN catalog.products AS p ON p.id = v.product_id AND p.store_id = v.store_id
WHERE v.id = :id AND v.store_id = platform.actor_store_id()
""")
REMOVE_TERMS = text("DELETE FROM trade.wholesale_terms WHERE variant_id = :id")
ORDERS = text("""
SELECT * FROM trade.bulk_orders
WHERE buyer_store_id = :store_id OR seller_store_id = :store_id
ORDER BY created_at DESC LIMIT 200
""")
ORDER = text("SELECT * FROM trade.bulk_orders WHERE id = :id")
LINES = text("""
SELECT order_id, line_no, variant_id, title, label, quantity, unit_paise
FROM trade.bulk_lines WHERE order_id = ANY(:ids) ORDER BY order_id, line_no
""")


def connection_from(row: Row[Any]) -> Connection:
    return Connection(
        row.id,
        row.from_store_id,
        row.to_store_id,
        ConnectionStatus(row.status),
        row.note,
        row.created_at,
    )


class Repository:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection

    async def partners(self, store_ids: set[UUID]) -> list[Partner]:
        if not store_ids:
            return []
        return [
            Partner(row.id, row.name, row.slug, tuple(row.kinds), row.city, row.is_live)
            for row in await self.connection.execute(PARTNERS, {"ids": list(store_ids)})
        ]

    async def names(self, store_ids: set[UUID]) -> dict[UUID, tuple[str, str]]:
        return {item.id: (item.name, item.slug) for item in await self.partners(store_ids)}


class SqlConnectionRepository(Repository):
    async def of_store(self, store_id: UUID) -> Sequence[Connection]:
        found = [
            connection_from(row)
            for row in await self.connection.execute(CONNECTIONS, {"store_id": store_id})
        ]
        names = await self.names({item.other(store_id) for item in found})
        return [
            replace(
                item,
                other_name=names.get(item.other(store_id), ("A store", ""))[0],
                other_slug=names.get(item.other(store_id), ("", ""))[1],
            )
            for item in found
        ]

    async def between(self, one: UUID, other: UUID) -> Connection | None:
        row = (await self.connection.execute(BETWEEN, {"one": one, "other": other})).first()
        return None if row is None else connection_from(row)

    async def add(self, connection: Connection) -> bool:
        statement = (
            insert(connections)
            .values(
                id=connection.id,
                from_store_id=connection.from_store_id,
                to_store_id=connection.to_store_id,
                status=connection.status.value,
                note=connection.note,
                created_at=connection.created_at,
                updated_at=connection.created_at,
            )
            .on_conflict_do_nothing()
            .returning(connections.c.id)
        )
        return (await self.connection.execute(statement)).first() is not None

    async def answer(self, connection_id: UUID, status: ConnectionStatus, store_id: UUID) -> bool:
        params = {"id": connection_id, "status": status.value, "store_id": store_id}
        return (await self.connection.execute(ANSWER, params)).first() is not None

    async def partner(self, store_id: UUID) -> Partner | None:
        found = await self.partners({store_id})
        return found[0] if found else None

    async def store_is_live(self, store_id: UUID) -> bool:
        return bool((await self.connection.execute(IS_LIVE, {"store_id": store_id})).scalar())


class SqlEnquiryRepository(Repository):
    async def of_store(self, store_id: UUID) -> Sequence[Enquiry]:
        rows = list(await self.connection.execute(ENQUIRIES, {"store_id": store_id}))
        others = {
            row.to_store_id if row.from_store_id == store_id else row.from_store_id for row in rows
        }
        names = await self.names(others)
        return [
            Enquiry(
                row.id,
                row.from_store_id,
                row.to_store_id,
                row.subject,
                row.created_at,
                row.updated_at,
                names.get(
                    row.to_store_id if row.from_store_id == store_id else row.from_store_id,
                    ("A store", ""),
                )[0],
            )
            for row in rows
        ]

    async def get(self, enquiry_id: UUID) -> Enquiry | None:
        row = (await self.connection.execute(ENQUIRY, {"id": enquiry_id})).first()
        if row is None:
            return None
        messages = tuple(
            Message(item.id, item.store_id, item.body, item.created_at)
            for item in await self.connection.execute(MESSAGES, {"id": enquiry_id})
        )
        names = await self.names({row.from_store_id, row.to_store_id})
        return Enquiry(
            row.id,
            row.from_store_id,
            row.to_store_id,
            row.subject,
            row.created_at,
            row.updated_at,
            " and ".join(
                names.get(side, ("A store", ""))[0] for side in (row.from_store_id, row.to_store_id)
            ),
            messages,
        )

    async def add(self, enquiry: Enquiry, first: Message) -> None:
        await self.connection.execute(
            insert(enquiries).values(
                id=enquiry.id,
                from_store_id=enquiry.from_store_id,
                to_store_id=enquiry.to_store_id,
                subject=enquiry.subject,
                created_at=enquiry.created_at,
                updated_at=enquiry.updated_at,
            )
        )
        await self.reply(enquiry.id, first)

    async def reply(self, enquiry_id: UUID, message: Message) -> None:
        await self.connection.execute(
            insert(enquiry_messages).values(
                id=message.id,
                enquiry_id=enquiry_id,
                store_id=message.store_id,
                body=message.body,
                created_at=message.created_at,
            )
        )
        await self.connection.execute(TOUCH, {"id": enquiry_id, "now": message.created_at})


class SqlTermsRepository(Repository):
    async def of_store(self, store_id: UUID) -> Sequence[Terms]:
        rows = await self.connection.execute(TERMS, {"store_id": store_id})
        return [Terms(*row) for row in rows]

    async def own_option(self, variant_id: UUID) -> tuple[UUID, str, str] | None:
        row = (await self.connection.execute(OWN_OPTION, {"id": variant_id})).first()
        return None if row is None else (row.product_id, row.title, row.label)

    async def put(self, terms: Terms) -> None:
        values = {
            "variant_id": terms.variant_id,
            "store_id": terms.store_id,
            "product_id": terms.product_id,
            "title": terms.title,
            "label": terms.label,
            "price_paise": terms.price_paise,
            "min_quantity": terms.min_quantity,
            "updated_at": text("now()"),
        }
        statement = insert(wholesale_terms).values(**values)
        changed = {
            key: statement.excluded[key]
            for key in values
            if key not in {"variant_id", "store_id", "product_id"}
        }
        await self.connection.execute(
            statement.on_conflict_do_update(index_elements=["variant_id"], set_=changed)
        )

    async def remove(self, variant_id: UUID) -> None:
        await self.connection.execute(REMOVE_TERMS, {"id": variant_id})


class SqlBulkRepository(Repository):
    async def complete(self, rows: list[Row[Any]], store_id: UUID | None) -> list[BulkOrder]:
        if not rows:
            return []
        grouped: dict[UUID, list[BulkLine]] = {}
        for line in await self.connection.execute(LINES, {"ids": [row.id for row in rows]}):
            grouped.setdefault(line.order_id, []).append(
                BulkLine(
                    line.line_no,
                    line.variant_id,
                    line.title,
                    line.label,
                    line.quantity,
                    line.unit_paise,
                )
            )
        sides = {row.buyer_store_id for row in rows} | {row.seller_store_id for row in rows}
        names = await self.names(sides)
        found = []
        for row in rows:
            other = row.seller_store_id if row.buyer_store_id == store_id else row.buyer_store_id
            found.append(
                BulkOrder(
                    row.id,
                    row.buyer_store_id,
                    row.seller_store_id,
                    BulkStatus(row.status),
                    row.total_paise,
                    row.note,
                    row.reply,
                    row.created_at,
                    row.updated_at,
                    tuple(grouped.get(row.id, [])),
                    names.get(other, ("A store", ""))[0],
                )
            )
        return found

    async def of_store(self, store_id: UUID) -> Sequence[BulkOrder]:
        rows = list(await self.connection.execute(ORDERS, {"store_id": store_id}))
        return await self.complete(rows, store_id)

    async def get(self, order_id: UUID) -> BulkOrder | None:
        rows = list(await self.connection.execute(ORDER, {"id": order_id}))
        found = await self.complete(rows, None)
        return found[0] if found else None

    async def add(self, order: BulkOrder) -> None:
        await self.connection.execute(
            insert(bulk_orders).values(
                id=order.id,
                buyer_store_id=order.buyer_store_id,
                seller_store_id=order.seller_store_id,
                status=order.status.value,
                total_paise=order.total_paise,
                note=order.note,
                reply=order.reply,
                created_at=order.created_at,
                updated_at=order.updated_at,
            )
        )
        await self.connection.execute(
            insert(bulk_lines),
            [
                {
                    "order_id": order.id,
                    "line_no": line.line_no,
                    "buyer_store_id": order.buyer_store_id,
                    "seller_store_id": order.seller_store_id,
                    "variant_id": line.variant_id,
                    "title": line.title,
                    "label": line.label,
                    "quantity": line.quantity,
                    "unit_paise": line.unit_paise,
                }
                for line in order.lines
            ],
        )

    async def change(self, order_id: UUID, **values: object) -> None:
        await self.connection.execute(
            bulk_orders.update().where(bulk_orders.c.id == order_id).values(**values)
        )
