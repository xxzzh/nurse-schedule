from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from fastapi import WebSocket
from sqlalchemy.orm import Session

from app.models.orm import OutboxNotification


class NotificationHub:
    """In-process WebSocket pub/sub hub paired with persistent OutboxNotification records."""

    def __init__(self) -> None:
        self._connections: dict[int, set[WebSocket]] = defaultdict(set)

    async def connect(self, user_id: int, ws: WebSocket) -> None:
        await ws.accept()
        self._connections[user_id].add(ws)

    def disconnect(self, user_id: int, ws: WebSocket) -> None:
        self._connections[user_id].discard(ws)

    async def push_to_user(self, user_id: int, message: dict[str, Any]) -> None:
        sockets = list(self._connections.get(user_id, set()))
        for ws in sockets:
            try:
                await ws.send_json(message)
            except Exception:
                self._connections[user_id].discard(ws)

    def schedule_push(self, user_id: int, message: dict[str, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.push_to_user(user_id, message))
        except RuntimeError:
            # Running in synchronous context (e.g. unit test / startup seed)
            pass


notification_hub = NotificationHub()


def enqueue_notification(
    db: Session,
    recipient_id: int,
    event_type: str,
    title: str,
    payload: dict[str, Any],
    channel: str = "WEBSOCKET",
) -> OutboxNotification:
    """Persist notification inside the same DB transaction (Transactional Outbox pattern)."""
    rec = OutboxNotification(
        recipient_id=recipient_id,
        channel=channel,
        event_type=event_type,
        title=title,
        payload=payload,
        delivery_status="SENT",
    )
    db.add(rec)
    db.flush()
    notification_hub.schedule_push(
        recipient_id,
        {
            "id": rec.id,
            "event_type": event_type,
            "title": title,
            "payload": payload,
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
        },
    )
    return rec
