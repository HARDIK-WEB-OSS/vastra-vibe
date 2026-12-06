from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict

from haatly.notifications.app.notifications import Notifications
from haatly.notifications.domain.model import NotificationsNotFoundError
from haatly.platform.public import ApiError
from haatly.stores.public import UserContextDep

router = APIRouter(tags=["notifications"])
NOT_FOUND = ApiError(status.HTTP_404_NOT_FOUND, "not_found", "not found")


def notifications_of(request: Request) -> Notifications:
    notifications: Notifications = request.app.state.notifications
    return notifications


NotificationsDep = Annotated[Notifications, Depends(notifications_of)]


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    kind: str
    title: str
    body: str
    link: str
    created_at: datetime
    unread: bool


class UnreadOut(BaseModel):
    unread: int


@router.get("/me/notifications")
async def latest(context: UserContextDep, notifications: NotificationsDep) -> list[NotificationOut]:
    found = await notifications.latest(context)
    return [NotificationOut.model_validate(item) for item in found]


@router.get("/me/notifications/unread")
async def unread(context: UserContextDep, notifications: NotificationsDep) -> UnreadOut:
    return UnreadOut(unread=await notifications.unread_count(context))


@router.post("/me/notifications/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_all(context: UserContextDep, notifications: NotificationsDep) -> None:
    await notifications.mark_read(context, None)


@router.post("/me/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_one(
    notification_id: UUID, context: UserContextDep, notifications: NotificationsDep
) -> None:
    try:
        await notifications.mark_read(context, notification_id)
    except NotificationsNotFoundError as error:
        raise NOT_FOUND from error
