from sqlalchemy.ext.asyncio import AsyncEngine

from haatly.platform.public import SqlUnitOfWork, TenantContext
from haatly.reviews.adapters.sql_reviews import (
    SqlStoreReviewRepository,
    SqlTradeReviewRepository,
)


class SqlReviewsUnitOfWork(SqlUnitOfWork):
    @property
    def reviews(self) -> SqlStoreReviewRepository:
        return SqlStoreReviewRepository(self.connection)

    @property
    def trade(self) -> SqlTradeReviewRepository:
        return SqlTradeReviewRepository(self.connection)


class SqlReviewsUnitOfWorkFactory:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    def __call__(self, context: TenantContext) -> SqlReviewsUnitOfWork:
        return SqlReviewsUnitOfWork(self.engine, context)
