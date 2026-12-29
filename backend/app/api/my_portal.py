from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.engine import compute_emergency_swap_plans
from app.models.orm import (
    Department,
    NurseWorkLedger,
    OutboxNotification,
    SchedulePlan,
    ScheduleSlot,
    SwapRequest,
    User,
    utcnow,
)
from app.schemas.api import (
    MyLedgerResponse,
    MySlotItem,
    MySwapRequestCreate,
    MySwapRequestItem,
    NotificationItem,
)
from app.services.engine_adapter import (
    load_dept_nurses,
    load_dept_policy,
    load_plan_slots_dto,
    load_shift_templates,
    load_unavailabilities,
    serialize_swap_plan,
)
from app.services.notification_hub import enqueue_notification

router = APIRouter(prefix="/api/v1/my", tags=["普通护士端（仅本人数据）"])

SHIFT_META = {
    "D": ("白班", "08:00 - 16:00"),
    "E": ("小夜班", "16:00 - 24:00"),
    "N": ("大夜班", "00:00 - 08:00"),
}


@router.get("/schedule", response_model=list[MySlotItem])
def get_my_schedule(
    start: date | None = Query(None),
    end: date | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MySlotItem]:
    """
    Strictly returns ONLY the logged-in nurse's own published schedule slots.
    Never accepts an external nurse_id parameter (prevents horizontal privilege escalation).
    """
    stmt = (
        select(ScheduleSlot)
        .join(SchedulePlan, SchedulePlan.id == ScheduleSlot.plan_id)
        .where(
            ScheduleSlot.nurse_id == current_user.id,
            SchedulePlan.status == "PUBLISHED",
            ScheduleSlot.status.in_(["ACTIVE", "REST_APPROVED"]),
        )
        .order_by(ScheduleSlot.shift_date.asc(), ScheduleSlot.id.asc())
    )
    if start:
        stmt = stmt.where(ScheduleSlot.shift_date >= start)
    if end:
        stmt = stmt.where(ScheduleSlot.shift_date <= end)

    rows = db.scalars(stmt).all()
    items: list[MySlotItem] = []
    for r in rows:
        sname, tw = SHIFT_META.get(r.shift_code, (r.shift_code, ""))
        items.append(
            MySlotItem(
                slot_id=r.id,
                plan_id=r.plan_id,
                shift_date=r.shift_date,
                shift_code=r.shift_code,
                shift_name=sname,
                time_window=tw,
                status=r.status,
                source_type=r.source_type,
                is_locked=r.is_locked,
            )
        )
    return items


@router.get("/ledger", response_model=MyLedgerResponse)
def get_my_ledger(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MyLedgerResponse:
    rows = db.scalars(
        select(NurseWorkLedger)
        .where(NurseWorkLedger.nurse_id == current_user.id)
        .order_by(NurseWorkLedger.created_at.desc())
    ).all()
    credit = sum(r.change_hours for r in rows if r.change_hours > 0)
    debt = sum(abs(r.change_hours) for r in rows if r.change_hours < 0)
    balance = round(sum(r.change_hours for r in rows), 2)
    return MyLedgerResponse(
        balance_hours=balance,
        total_credit_hours=round(credit, 2),
        total_debt_hours=round(debt, 2),
        entries=[
            {
                "id": r.id,
                "change_hours": r.change_hours,
                "entry_type": r.entry_type,
                "remark": r.remark,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    )


@router.get("/notifications", response_model=list[NotificationItem])
def get_my_notifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[NotificationItem]:
    rows = db.scalars(
        select(OutboxNotification)
        .where(OutboxNotification.recipient_id == current_user.id)
        .order_by(OutboxNotification.created_at.desc())
        .limit(50)
    ).all()
    return [
        NotificationItem(
            id=r.id,
            event_type=r.event_type,
            title=r.title,
            payload=r.payload,
            delivery_status=r.delivery_status,
            acked_at=r.acked_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/notifications/{notification_id}/ack")
def ack_my_notification(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    rec = db.get(OutboxNotification, notification_id)
    if rec is None or rec.recipient_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="通知不存在")
    rec.delivery_status = "ACKED"
    rec.acked_at = utcnow()
    db.commit()
    return {"ok": True, "id": rec.id, "acked_at": rec.acked_at.isoformat()}


@router.post("/swap-requests", response_model=MySwapRequestItem)
def submit_emergency_swap_request(
    body: MySwapRequestCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MySwapRequestItem:
    """
    Ordinary nurse submits pre-shift emergency leave / swap request.
    1. Enforces idempotency via Idempotency-Key header.
    2. Verifies slot ownership and active status.
    3. Pre-computes Top-3 smart replacement & makeup plans immediately with current snapshot_hash.
    4. Notifies all Head Nurses in the department immediately via Transactional Outbox + WebSocket.
    """
    idem_key = (idempotency_key or f"req-{current_user.id}-{body.target_slot_id}-{uuid.uuid4().hex[:8]}").strip()

    # Idempotency check
    existing = db.scalar(select(SwapRequest).where(SwapRequest.idempotency_key == idem_key))
    if existing is not None:
        if existing.applicant_id != current_user.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="幂等键冲突")
        slot = db.get(ScheduleSlot, existing.target_slot_id)
        return _serialize_my_swap(existing, slot)

    slot = db.get(ScheduleSlot, body.target_slot_id)
    if slot is None or slot.nurse_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到属于您的目标班次")
    if slot.status != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该班次已非有效状态，无法重复请假")

    plan = db.get(SchedulePlan, slot.plan_id)
    if plan is None or plan.status != "PUBLISHED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该排班表尚未发布，无法发起调班")

    # Prevent duplicate open request for the same slot
    dup_open = db.scalar(
        select(SwapRequest).where(
            SwapRequest.target_slot_id == slot.id,
            SwapRequest.status.in_(["PENDING", "CALCULATED", "NO_SOLUTION"]),
        )
    )
    if dup_open is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该班次已有处理中的请假调班申请，请勿重复提交")

    dept = db.get(Department, current_user.dept_id)
    policy = load_dept_policy(dept)  # type: ignore[arg-type]
    templates = load_shift_templates(db, current_user.dept_id)
    nurses_dto = load_dept_nurses(db, current_user.dept_id)
    all_slots_dto = load_plan_slots_dto(db, plan.id)
    unavails = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], plan.start_date, plan.end_date)

    applicant_dto = next((n for n in nurses_dto if n.nurse_id == current_user.id), None)
    target_slot_dto = next((s for s in all_slots_dto if s.slot_id == slot.id), None)
    if applicant_dto is None or target_slot_dto is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未能定位您的排班档案")

    # Auto-escalate urgency if shift starts within urgent_lead_hours
    urgency = body.urgency_level
    shift_start_hour = templates[slot.shift_code].start_hour  # type: ignore[index]
    shift_start_dt = datetime(
        slot.shift_date.year, slot.shift_date.month, slot.shift_date.day,
        shift_start_hour, 0, tzinfo=timezone(timedelta(hours=8)),
    )
    now_local = datetime.now(timezone(timedelta(hours=8)))
    if shift_start_dt - now_local <= timedelta(hours=policy.urgent_lead_hours):
        urgency = "URGENT"

    candidate_plans = compute_emergency_swap_plans(
        applicant=applicant_dto,
        target_slot=target_slot_dto,
        nurses=nurses_dto,
        all_slots=all_slots_dto,
        plan_start_date=plan.start_date,
        plan_end_date=plan.end_date,
        policy=policy,
        templates=templates,
        unavailabilities=unavails,
        urgency_level=urgency,
        max_plans=3,
    )

    serialized_plans = [serialize_swap_plan(p) for p in candidate_plans]
    has_green = any(p.alert_level == "GREEN" for p in candidate_plans)

    req = SwapRequest(
        idempotency_key=idem_key,
        dept_id=current_user.dept_id,
        plan_id=plan.id,
        applicant_id=current_user.id,
        target_slot_id=slot.id,
        urgency_level=urgency,
        reason=body.reason.strip(),
        status="CALCULATED" if has_green else "NO_SOLUTION",
        snapshot_hash=plan.dept_version_hash,
        candidate_plans=serialized_plans,
    )
    db.add(req)
    db.flush()

    # Notify Head Nurses in the same department immediately
    head_nurses = db.scalars(
        select(User).where(User.dept_id == current_user.dept_id, User.role == "HEAD_NURSE", User.is_active == True)  # noqa: E712
    ).all()
    sname = SHIFT_META.get(slot.shift_code, (slot.shift_code, ""))[0]
    for hn in head_nurses:
        enqueue_notification(
            db=db,
            recipient_id=hn.id,
            event_type="SWAP_REQUESTED",
            title=f"{'【紧急】' if urgency == 'URGENT' else ''}临时请假申请：{current_user.full_name} ({slot.shift_date} {sname})",
            payload={
                "swap_request_id": req.id,
                "applicant_name": current_user.full_name,
                "shift_date": slot.shift_date.isoformat(),
                "shift_code": slot.shift_code,
                "urgency_level": urgency,
                "reason": req.reason,
                "candidate_count": len(serialized_plans),
            },
        )

    db.commit()
    db.refresh(req)
    return _serialize_my_swap(req, slot)


@router.get("/swap-requests", response_model=list[MySwapRequestItem])
def list_my_swap_requests(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MySwapRequestItem]:
    rows = db.scalars(
        select(SwapRequest)
        .where(SwapRequest.applicant_id == current_user.id)
        .order_by(SwapRequest.created_at.desc())
    ).all()
    res: list[MySwapRequestItem] = []
    for req in rows:
        slot = db.get(ScheduleSlot, req.target_slot_id)
        res.append(_serialize_my_swap(req, slot))
    return res


@router.post("/swap-requests/{swap_id}/cancel")
def cancel_my_swap_request(
    swap_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    req = db.get(SwapRequest, swap_id)
    if req is None or req.applicant_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="申请不存在")
    if req.status not in ("PENDING", "CALCULATED", "NO_SOLUTION"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该申请已被审批，无法撤销")
    req.status = "CANCELLED"
    req.version += 1
    db.commit()
    return {"ok": True, "status": req.status}


def _serialize_my_swap(req: SwapRequest, slot: ScheduleSlot | None) -> MySwapRequestItem:
    sc = slot.shift_code if slot else "D"
    sd = slot.shift_date if slot else date.today()
    sname = SHIFT_META.get(sc, (sc, ""))[0]
    makeup_date: str | None = None
    makeup_shift_name: str | None = None
    if req.status == "APPROVED" and req.selected_plan_idx is not None and req.candidate_plans:
        if 0 <= req.selected_plan_idx < len(req.candidate_plans):
            chosen = req.candidate_plans[req.selected_plan_idx]
            makeup_date = chosen.get("makeup_date")
            ms = chosen.get("makeup_shift")
            if ms:
                makeup_shift_name = SHIFT_META.get(ms, (ms, ""))[0]
    return MySwapRequestItem(
        id=req.id,
        target_slot_id=req.target_slot_id,
        target_date=sd,
        target_shift_code=sc,
        target_shift_name=sname,
        urgency_level=req.urgency_level,
        reason=req.reason,
        status=req.status,
        review_comment=req.review_comment,
        makeup_date=makeup_date,
        makeup_shift_name=makeup_shift_name,
        created_at=req.created_at,
    )
