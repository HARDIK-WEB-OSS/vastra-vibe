from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from haatly.notifications.adapters.tables import notifications
from haatly.notifications.domain.model import Notification

COLUMNS = (
    notifications.c.id,
    notifications.c.kind,
    notifications.c.title,
    notifications.c.body,
    notifications.c.link,
    notifications.c.created_at,
    notifications.c.read_at,
)


class SqlNotificationRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection

    async def latest(self, user_id: UUID, limit: int) -> Sequence[Notification]:
        statement = (
            select(*COLUMNS)
            .where(notifications.c.user_id == user_id)
            .order_by(notifications.c.created_at.desc(), notifications.c.id)
            .limit(limit)
        )
        rows = await self.connection.execute(statement)
        return [Notification(*row) for row in rows]

    async def unread_count(self, user_id: UUID) -> int:
        statement = select(func.count()).where(
            notifications.c.user_id == user_id, notifications.c.read_at.is_(None)
        )
        return int((await self.connection.execute(statement)).scalar_one())

    async def mark_read(self, user_id: UUID, notification_id: UUID | None, now: datetime) -> int:
        conditions = [notifications.c.user_id == user_id, notifications.c.read_at.is_(None)]
        if notification_id is not None:
            conditions.append(notifications.c.id == notification_id)
        statement = update(notifications).where(*conditions).values(read_at=now)
        return (await self.connection.execute(statement)).rowcount
