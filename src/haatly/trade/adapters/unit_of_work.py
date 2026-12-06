from sqlalchemy.ext.asyncio import AsyncEngine

from haatly.platform.public import SqlUnitOfWork, TenantContext
from haatly.trade.adapters.sql_trade import (
    SqlBulkRepository,
    SqlConnectionRepository,
    SqlEnquiryRepository,
    SqlTermsRepository,
)


class SqlTradeUnitOfWork(SqlUnitOfWork):
    @property
    def connections(self) -> SqlConnectionRepository:
        return SqlConnectionRepository(self.connection)

    @property
    def enquiries(self) -> SqlEnquiryRepository:
        return SqlEnquiryRepository(self.connection)

    @property
    def terms(self) -> SqlTermsRepository:
        return SqlTermsRepository(self.connection)

    @property
    def orders(self) -> SqlBulkRepository:
        return SqlBulkRepository(self.connection)


class SqlTradeUnitOfWorkFactory:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    def __call__(self, context: TenantContext) -> SqlTradeUnitOfWork:
        return SqlTradeUnitOfWork(self.engine, context)
