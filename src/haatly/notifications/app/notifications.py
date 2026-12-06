from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, Self
from uuid import UUID

from haatly.notifications.domain.model import MAX_SHOWN, Notification, NotificationsNotFoundError
from haatly.platform.kernel import Clock, TenantContext, UnitOfWork


class NotificationRepository(Protocol):
    async def latest(self, user_id: UUID, limit: int) -> Sequence[Notification]: ...

    async def unread_count(self, user_id: UUID) -> int: ...

    async def mark_read(
        self, user_id: UUID, notification_id: UUID | None, now: datetime
    ) -> int: ...


class NotificationsUnitOfWork(UnitOfWork, Protocol):
    @property
    def notifications(self) -> NotificationRepository: ...

    async def __aenter__(self) -> Self: ...


class NotificationsUnitOfWorkFactory(Protocol):
    def __call__(self, context: TenantContext) -> NotificationsUnitOfWork: ...


def reader(context: TenantContext) -> UUID:
    if context.user_id is None:
        raise NotificationsNotFoundError
    return context.user_id


class Notifications:
    def __init__(self, uow_factory: NotificationsUnitOfWorkFactory, clock: Clock) -> None:
        self.uow_factory = uow_factory
        self.clock = clock

    async def latest(self, context: TenantContext) -> list[Notification]:
        async with self.uow_factory(context) as uow:
            return list(await uow.notifications.latest(reader(context), MAX_SHOWN))

    async def unread_count(self, context: TenantContext) -> int:
        async with self.uow_factory(context) as uow:
            return await uow.notifications.unread_count(reader(context))

    async def mark_read(self, context: TenantContext, notification_id: UUID | None) -> None:
        async with self.uow_factory(context) as uow:
            changed = await uow.notifications.mark_read(
                reader(context), notification_id, self.clock.now()
            )
        if notification_id is not None and changed == 0:
            raise NotificationsNotFoundError
