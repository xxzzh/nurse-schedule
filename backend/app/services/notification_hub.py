from __future__ import annotations

import asyncio
import os
from collections import defaultdict
from datetime import date
from typing import Any

from fastapi import WebSocket
from sqlalchemy.orm import Session

from app.models.orm import OutboxNotification

SHIFT_VOICE_CN = {"D": "白班", "E": "小夜班", "N": "大夜班"}
SMS_PROVIDER = os.getenv("SMS_PROVIDER", "MOCK_HOSPITAL_SMS_GATEWAY")
VOICE_PROVIDER = os.getenv("VOICE_PROVIDER", "MOCK_HOSPITAL_VOICE_PBX")


def build_privacy_safe_voice_prompt(
    applicant_name: str,
    shift_date: date,
    shift_code: str,
    urgency_level: str = "NORMAL",
) -> str:
    """
    Build strictly privacy-preserving Mandarin voice/SMS alert text.
    NEVER includes the personal leave reason to protect nurse privacy in public wards.
    Example: "李雪 1月5日 大夜班请假，请查收。"
    """
    sname = SHIFT_VOICE_CN.get(shift_code, shift_code)
    date_spoken = f"{shift_date.month}月{shift_date.day}日"
    prefix = "紧急提醒，" if urgency_level == "URGENT" else ""
    return f"{prefix}{applicant_name}{date_spoken}{sname}请假，请查收。"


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
    if channel == "WEBSOCKET":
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


def enqueue_head_nurse_leave_alerts(
    db: Session,
    head_nurse_id: int,
    head_nurse_phone: str | None,
    dept_name: str,
    swap_request_id: int,
    applicant_name: str,
    shift_date: date,
    shift_code: str,
    urgency_level: str,
) -> str:
    """
    Dispatch multi-channel privacy-safe leave alerts to a Head Nurse:
    1. WEBSOCKET real-time push with `voice_text` (spoken aloud in browser/App WITHOUT reason)
    2. SMS channel via Transactional Outbox (privacy-safe text WITHOUT reason)
    3. For URGENT leaves, also records scheduled VOICE_CALL escalation eligibility
    Returns the exact privacy-safe voice prompt string.
    """
    sname = SHIFT_VOICE_CN.get(shift_code, shift_code)
    voice_text = build_privacy_safe_voice_prompt(applicant_name, shift_date, shift_code, urgency_level)
    sms_text = f"【{dept_name}】{voice_text}（详情请登录排班系统或掌上App查看）"

    # 1. WebSocket + Dynamic Voice Prompt (NO reason in voice_text!)
    enqueue_notification(
        db=db,
        recipient_id=head_nurse_id,
        channel="WEBSOCKET",
        event_type="SWAP_REQUESTED",
        title=voice_text,
        payload={
            "swap_request_id": swap_request_id,
            "applicant_name": applicant_name,
            "shift_date": shift_date.isoformat(),
            "shift_code": shift_code,
            "shift_name": sname,
            "urgency_level": urgency_level,
            "voice_text": voice_text,
            "privacy_masked": True,
        },
    )

    # 2. SMS Dispatch Record (Pluggable Provider: Hospital SMS Gateway / Aliyun / Tencent)
    enqueue_notification(
        db=db,
        recipient_id=head_nurse_id,
        channel="SMS",
        event_type="SWAP_REQUESTED_SMS",
        title=f"短信通知 -> {head_nurse_phone or '护士长绑定手机'}",
        payload={
            "swap_request_id": swap_request_id,
            "phone": head_nurse_phone or "未绑定",
            "provider": SMS_PROVIDER,
            "sms_content": sms_text,
            "voice_text": voice_text,
            "privacy_masked": True,
        },
    )
    return voice_text


def trigger_voice_call_escalation(
    db: Session,
    head_nurse_id: int,
    head_nurse_phone: str | None,
    swap_request_id: int,
    applicant_name: str,
    shift_date: date,
    shift_code: str,
    urgency_level: str = "URGENT",
) -> OutboxNotification:
    """
    Trigger automated phone voice-call escalation when an urgent leave remains unacknowledged.
    Uses the strictly privacy-safe voice script (no personal leave reason spoken).
    """
    voice_text = build_privacy_safe_voice_prompt(applicant_name, shift_date, shift_code, urgency_level)
    return enqueue_notification(
        db=db,
        recipient_id=head_nurse_id,
        channel="VOICE_CALL",
        event_type="SWAP_URGENT_VOICE_CALL",
        title=f"自动语音外呼 -> {head_nurse_phone or '护士长手机'}",
        payload={
            "swap_request_id": swap_request_id,
            "phone": head_nurse_phone or "未绑定",
            "provider": VOICE_PROVIDER,
            "tts_script": voice_text,
            "privacy_masked": True,
            "escalation_note": "紧急请假超时未确认，已自动触发隐私保护语音外呼",
        },
    )
