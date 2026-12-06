from sqlalchemy.ext.asyncio import AsyncEngine

from haatly.notifications.adapters.sql_notifications import SqlNotificationRepository
from haatly.platform.public import SqlUnitOfWork, TenantContext


class SqlNotificationsUnitOfWork(SqlUnitOfWork):
    @property
    def notifications(self) -> SqlNotificationRepository:
        return SqlNotificationRepository(self.connection)


class SqlNotificationsUnitOfWorkFactory:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    def __call__(self, context: TenantContext) -> SqlNotificationsUnitOfWork:
        return SqlNotificationsUnitOfWork(self.engine, context)
