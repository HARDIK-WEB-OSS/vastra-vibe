from sqlalchemy.ext.asyncio import AsyncEngine

from haatly.engagement.adapters.sql_engagement import (
    SqlMemberGate,
    SqlPickupRepository,
    SqlRequestRepository,
    SqlVisitRepository,
)
from haatly.platform.public import SqlUnitOfWork, TenantContext


class SqlEngagementUnitOfWork(SqlUnitOfWork):
    @property
    def gate(self) -> SqlMemberGate:
        return SqlMemberGate(self.connection)

    @property
    def requests(self) -> SqlRequestRepository:
        return SqlRequestRepository(self.connection)

    @property
    def visits(self) -> SqlVisitRepository:
        return SqlVisitRepository(self.connection)

    @property
    def pickups(self) -> SqlPickupRepository:
        return SqlPickupRepository(self.connection)


class SqlEngagementUnitOfWorkFactory:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    def __call__(self, context: TenantContext) -> SqlEngagementUnitOfWork:
        return SqlEngagementUnitOfWork(self.engine, context)
