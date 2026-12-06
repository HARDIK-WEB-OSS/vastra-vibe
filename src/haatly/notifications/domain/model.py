from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

MAX_SHOWN = 50


class NotificationsNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class Notification:
    id: UUID
    kind: str
    title: str
    body: str
    link: str
    created_at: datetime
    read_at: datetime | None

    @property
    def unread(self) -> bool:
        return self.read_at is None
