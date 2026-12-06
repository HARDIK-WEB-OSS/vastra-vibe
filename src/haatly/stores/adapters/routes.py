from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import text

from haatly.identity.public import (
    Principal,
    accounts_of,
    presented_token,
    set_session_cookie,
)
from haatly.platform.public import (
    ActorRole,
    ApiError,
    NonBlank,
    NulStripped,
    PageAfter,
    PageSize,
    TenantContext,
    bounded,
    page_body,
    read_for,
)
from haatly.stores.app.callers import Callers
from haatly.stores.app.ports import AlreadyOwnsStoreError, SlugTakenError
from haatly.stores.app.stores import (
    AdminCannotOpenStoreError,
    NotAllowedError,
    StoreNotFoundError,
    Stores,
)
from haatly.stores.domain.model import (
    InvalidSlugError,
    PriceVisibility,
    Store,
    StoreChanges,
    StoreKind,
    StoreStatus,
)

NameText = Annotated[str, NulStripped, bounded(120), NonBlank]


def optional_text(max_length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, max_length=max_length)


LineText = Annotated[str, NulStripped, optional_text(300)]
CityText = Annotated[str, NulStripped, optional_text(80)]
HoursText = Annotated[str, NulStripped, optional_text(200)]
BenefitText = Annotated[str, NulStripped, bounded(120), NonBlank]
PhoneText = Annotated[str, NulStripped, Field(pattern=r"^([6-9][0-9]{9})?$")]
KindList = Annotated[list[StoreKind], Field(min_length=1, max_length=3)]
SlugText = Annotated[str, NulStripped, bounded(50), NonBlank]
DescriptionText = Annotated[str, NulStripped, bounded(2000), NonBlank]


class NewStore(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"name": "{new_name}", "slug": "{new_slug}"}]},
    )
    name: NameText
    slug: SlugText
    kinds: KindList = Field(default_factory=lambda: [StoreKind.RETAILER])


class FeeIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"examples": [{"platform_fee_bps": 250}]}
    )
    platform_fee_bps: Annotated[int, Field(ge=0, le=10_000, strict=True)]


class FeeOut(BaseModel):
    store_id: UUID
    platform_fee_bps: int


class StorePatch(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"description": "{new_name}", "is_published": True}]},
    )
    name: NameText | None = None
    description: DescriptionText | None = None
    is_published: bool | None = None
    price_visibility: PriceVisibility | None = None
    kinds: KindList | None = None
    address_line: LineText | None = None
    city: CityText | None = None
    phone: PhoneText | None = None
    opening_hours: HoursText | None = None
    benefits: Annotated[list[BenefitText], Field(max_length=8)] | None = None
    min_order_note: LineText | None = None

    def changes(self) -> StoreChanges:
        return StoreChanges(
            name=self.name,
            description=self.description,
            is_published=self.is_published,
            price_visibility=self.price_visibility,
            kinds=None if self.kinds is None else tuple(self.kinds),
            address_line=self.address_line,
            city=self.city,
            phone=self.phone,
            opening_hours=self.opening_hours,
            benefits=None if self.benefits is None else tuple(self.benefits),
            min_order_note=self.min_order_note,
        )


class PublicStoreOut(BaseModel):
    id: UUID
    name: str
    slug: str
    description: str
    kinds: list[StoreKind] = Field(default_factory=list)
    address_line: str = ""
    city: str = ""
    phone: str = ""
    opening_hours: str = ""
    benefits: list[str] = Field(default_factory=list)
    min_order_note: str = ""
    price_visibility: PriceVisibility = PriceVisibility.MEMBERS
    is_live: bool = True

    @staticmethod
    def profile(store: Store) -> dict[str, Any]:
        return {
            "id": store.id,
            "name": store.name,
            "slug": store.slug,
            "description": store.description,
            "kinds": list(store.kinds),
            "address_line": store.address_line,
            "city": store.city,
            "phone": store.phone,
            "opening_hours": store.opening_hours,
            "benefits": list(store.benefits),
            "min_order_note": store.min_order_note,
            "price_visibility": store.price_visibility,
            "is_live": store.is_live,
        }

    @classmethod
    def of(cls, store: Store) -> "PublicStoreOut":
        return cls(**cls.profile(store))


class StoreOut(PublicStoreOut):
    owner_user_id: UUID
    status: StoreStatus
    is_published: bool
    price_visibility: PriceVisibility
    platform_fee_bps: int

    @classmethod
    def of(cls, store: Store) -> "StoreOut":
        return cls(
            **cls.profile(store),
            owner_user_id=store.owner_user_id,
            status=store.status,
            is_published=store.is_published,
            platform_fee_bps=store.platform_fee_bps,
        )


def stores_of(request: Request) -> Stores:
    stores: Stores = request.app.state.stores
    return stores


StoresDep = Annotated[Stores, Depends(stores_of)]


def callers_of(request: Request) -> Callers:
    callers: Callers = request.app.state.callers
    return callers


async def current_context(request: Request) -> TenantContext:
    return await callers_of(request).context_for(presented_token(request))


ContextDep = Annotated[TenantContext, Depends(current_context)]


def require_user(context: ContextDep) -> TenantContext:
    if context.user_id is None:
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "not_authenticated", "sign in first")
    return context


def require_seller(context: Annotated[TenantContext, Depends(require_user)]) -> TenantContext:
    if context.role is not ActorRole.SELLER:
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "you have no store")
    return context


def require_admin(context: Annotated[TenantContext, Depends(require_user)]) -> TenantContext:
    if context.role is not ActorRole.ADMIN:
        raise ApiError(status.HTTP_403_FORBIDDEN, "forbidden", "admins only")
    return context


UserContextDep = Annotated[TenantContext, Depends(require_user)]
SellerContextDep = Annotated[TenantContext, Depends(require_seller)]
AdminContextDep = Annotated[TenantContext, Depends(require_admin)]
NOT_FOUND = ApiError(status.HTTP_404_NOT_FOUND, "not_found", "store not found")

router = APIRouter()
fee_router = APIRouter()
SESSION_COOKIE_NAME = "haatly_session"


@router.post("/stores", status_code=status.HTTP_201_CREATED)
async def create_store(
    body: NewStore,
    context: UserContextDep,
    request: Request,
    response: Response,
    stores: StoresDep,
) -> StoreOut:
    if not await request.app.state.recovery.is_verified(context.user_id):
        raise ApiError(403, "email_not_verified", "confirm your email before opening a store")
    try:
        store = await stores.create(
            context, body.name, body.slug, owner_verified=True, kinds=tuple(body.kinds)
        )
    except InvalidSlugError as error:
        raise ApiError(422, "validation_error", "slug is not acceptable") from error
    except SlugTakenError as error:
        raise ApiError(409, "slug_taken", "that slug is taken") from error
    except AdminCannotOpenStoreError as error:
        raise ApiError(403, "admins_cannot_open_stores", "admins cannot open stores") from error
    except (AlreadyOwnsStoreError, NotAllowedError) as error:
        raise ApiError(409, "already_has_store", "you already have a store") from error
    principal = Principal(store.owner_user_id, is_admin=False)
    token = await accounts_of(request).rotate(principal, presented_token(request) or "")
    set_session_cookie(response, token)
    return StoreOut.of(store)


DIRECTORY_SEARCH = text("""
SELECT id, name, slug, kinds, city FROM stores.directory
WHERE (CAST(:kind AS text) = '' OR CAST(:kind AS text) = ANY(kinds))
  AND (CAST(:q AS text) = ''
       OR name ILIKE '%' || CAST(:q AS text) || '%'
       OR city ILIKE '%' || CAST(:q AS text) || '%')
ORDER BY name, id
LIMIT 60
""")


class DirectoryEntry(BaseModel):
    id: UUID
    name: str
    slug: str
    kinds: list[StoreKind]
    city: str


SearchText = Annotated[str, Query(max_length=80)]
KindFilter = Annotated[StoreKind | Literal[""], Query()]


@router.get("/stores")
async def store_directory(
    request: Request, context: ContextDep, kind: KindFilter = "", q: SearchText = ""
) -> list[DirectoryEntry]:
    needle = q.replace("\\", "").replace("%", "").replace("_", " ").strip()
    params = {"kind": str(kind), "q": needle}
    rows = await read_for(request, context, DIRECTORY_SEARCH, params)
    return [
        DirectoryEntry(id=row.id, name=row.name, slug=row.slug, kinds=row.kinds, city=row.city)
        for row in rows
    ]


@router.get("/stores/{store_id}")
async def public_store(store_id: UUID, context: ContextDep, stores: StoresDep) -> PublicStoreOut:
    try:
        return PublicStoreOut.of(await stores.visible(context, store_id))
    except StoreNotFoundError as error:
        raise NOT_FOUND from error


@router.get("/seller/store")
async def own_store(context: SellerContextDep, stores: StoresDep) -> StoreOut:
    return StoreOut.of(await stores.own(context))


@router.patch("/seller/store")
async def update_own_store(
    body: StorePatch, context: SellerContextDep, stores: StoresDep
) -> StoreOut:
    changes = body.changes()
    try:
        return StoreOut.of(await stores.update_own(context, changes))
    except StoreNotFoundError as error:
        raise NOT_FOUND from error


ADMIN_OVERVIEW = text("SELECT metric, amount FROM platform.admin_overview()")


@router.get("/admin/overview")
async def admin_overview(request: Request, context: AdminContextDep) -> dict[str, int]:
    rows = await read_for(request, context, ADMIN_OVERVIEW, {})
    return {row.metric: int(row.amount) for row in rows}


@router.get("/admin/stores")
async def stores_by_status(
    context: AdminContextDep,
    stores: StoresDep,
    after: PageAfter,
    status: StoreStatus = StoreStatus.PENDING,
    limit: PageSize = 50,
) -> dict[str, Any]:
    return page_body(await stores.by_status(context, status, limit, after), StoreOut.of)


async def moderate(context: TenantContext, stores: Stores, store_id: UUID, action: str) -> StoreOut:
    try:
        return StoreOut.of(await stores.moderate(context, store_id, action))
    except StoreNotFoundError as error:
        raise NOT_FOUND from error


@router.post("/admin/stores/{store_id}/approve")
async def approve_store(store_id: UUID, context: AdminContextDep, stores: StoresDep) -> StoreOut:
    return await moderate(context, stores, store_id, "approve")


@router.post("/admin/stores/{store_id}/suspend")
async def suspend_store(store_id: UUID, context: AdminContextDep, stores: StoresDep) -> StoreOut:
    return await moderate(context, stores, store_id, "suspend")


@router.post("/admin/stores/{store_id}/reinstate")
async def reinstate_store(store_id: UUID, context: AdminContextDep, stores: StoresDep) -> StoreOut:
    return await moderate(context, stores, store_id, "reinstate")


@fee_router.put("/admin/stores/{store_id}/platform-fee")
async def set_platform_fee(
    store_id: UUID, body: FeeIn, context: AdminContextDep, stores: StoresDep
) -> FeeOut:
    try:
        bps = await stores.set_platform_fee(context, store_id, body.platform_fee_bps)
    except StoreNotFoundError as error:
        raise NOT_FOUND from error
    return FeeOut(store_id=store_id, platform_fee_bps=bps)


class DeletionIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"examples": [{"password": "{password}"}]}
    )
    password: str


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    body: DeletionIn, context: UserContextDep, request: Request, response: Response
) -> None:
    if context.role is ActorRole.SELLER:
        raise ApiError(409, "close_store_first", "a store owner cannot delete the account yet")
    try:
        await request.app.state.recovery.delete_account(context.user_id, body.password)
    except PermissionError as error:
        raise ApiError(403, "wrong_password", "the password is not right") from error
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")


STORE_BY_SLUG = text("""
SELECT id FROM stores.stores WHERE slug = :slug
""")


@router.get("/store-by-slug/{slug}")
async def store_by_slug(
    slug: Annotated[str, Path(max_length=60)],
    request: Request,
    context: ContextDep,
    stores: StoresDep,
) -> PublicStoreOut:
    rows = await read_for(request, context, STORE_BY_SLUG, {"slug": slug})
    if not rows:
        raise NOT_FOUND
    try:
        return PublicStoreOut.of(await stores.visible(context, rows[0].id))
    except StoreNotFoundError as error:
        raise NOT_FOUND from error
