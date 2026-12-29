from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.concurrency import dept_lock_manager
from app.core.security import hash_password, require_roles
from app.db.session import get_db
from app.engine import audit_schedule, compute_emergency_swap_plans, generate_schedule
from app.engine.types import SlotDTO
from app.engine.validator import check_nurse_window_constraints, check_shift_composition
from app.models.orm import (
    AuditReportRecord,
    Department,
    NurseProfile,
    NurseUnavailability,
    NurseWorkLedger,
    OutboxNotification,
    ScheduleAuditLog,
    SchedulePlan,
    ScheduleSlot,
    SwapRequest,
    User,
    utcnow,
)
from app.schemas.api import (
    DeptPolicyUpdate,
    GeneratePlanRequest,
    MutualSwapRecommendRequest,
    MutualSwapRequest,
    NurseCreateRequest,
    NurseProfileManageItem,
    NurseProfileUpdate,
    SlotManualUpdateRequest,
    SwapApproveRequest,
    SwapRejectRequest,
    UnavailabilityCreate,
)
from app.services.engine_adapter import (
    load_dept_nurses,
    load_dept_policy,
    load_plan_slots_dto,
    load_shift_templates,
    load_unavailabilities,
    refresh_plan_snapshot_hash,
    save_audit_report,
    serialize_audit_report,
    serialize_swap_plan,
)
from app.services.excel_exporter import build_schedule_excel_bytes
from app.services.notification_hub import (
    build_privacy_safe_voice_prompt,
    enqueue_notification,
    trigger_voice_call_escalation,
)

router = APIRouter(prefix="/api/v1/manage", tags=["护士长及管理工作台"])
SHIFT_CN = {"D": "白班", "E": "小夜班", "N": "大夜班"}


# ==================== 1. 科室策略配置 ====================
@router.get("/policy")
def get_dept_policy(
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> dict:
    dept = db.get(Department, current_user.dept_id)
    templates = load_shift_templates(db, current_user.dept_id)
    return {
        "dept_id": dept.id,  # type: ignore[union-attr]
        "dept_name": dept.name,  # type: ignore[union-attr]
        "schedule_policy": dept.schedule_policy,  # type: ignore[union-attr]
        "shift_templates": [
            {
                "shift_code": t.shift_code,
                "shift_name": t.shift_name,
                "time_window": f"{t.start_hour:02d}:00 - {t.end_hour:02d}:00",
                "required_count": t.required_count,
                "min_senior_count": t.min_senior_count,
                "min_total_capability": t.min_total_capability,
                "workload_weight": t.workload_weight,
            }
            for t in templates.values()
        ],
    }


@router.put("/policy")
def update_dept_policy(
    body: DeptPolicyUpdate,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    dept = db.get(Department, current_user.dept_id)
    if dept is None:
        raise HTTPException(status_code=404, detail="科室不存在")
    new_policy = dict(dept.schedule_policy or {})
    new_policy.update(body.model_dump())
    dept.schedule_policy = new_policy
    db.add(ScheduleAuditLog(dept_id=dept.id, actor_id=current_user.id, action="UPDATE_POLICY", target_type="department", target_id=dept.id, detail=new_policy))
    db.commit()
    return {"ok": True, "schedule_policy": dept.schedule_policy}


# ==================== 2. 护士全维档案与能力/年龄标记 ====================
@router.get("/nurses", response_model=list[NurseProfileManageItem])
def list_dept_nurses(
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> list[NurseProfileManageItem]:
    dept = db.get(Department, current_user.dept_id)
    policy = load_dept_policy(dept)  # type: ignore[arg-type]
    nurses_dto = load_dept_nurses(db, current_user.dept_id)
    users_map = {
        u.id: u
        for u in db.scalars(select(User).where(User.dept_id == current_user.dept_id, User.role == "NURSE")).all()
    }
    profs_map = {
        p.user_id: p
        for p in db.scalars(select(NurseProfile).where(NurseProfile.user_id.in_(list(users_map.keys())))).all()
    }

    items: list[NurseProfileManageItem] = []
    for dto in nurses_dto:
        u = users_map[dto.nurse_id]
        p = profs_map[dto.nurse_id]
        items.append(
            NurseProfileManageItem(
                user_id=dto.nurse_id,
                employee_no=dto.employee_no,
                full_name=dto.full_name,
                phone=u.phone,
                age=dto.age,
                years_of_service=dto.years_of_service,
                nursing_level=dto.nursing_level,
                emergency_skill=dto.emergency_skill,
                workload_capacity=dto.workload_capacity,
                communication_skill=dto.communication_skill,
                capability_score=dto.capability_score,
                can_mentor=dto.can_mentor,
                is_pregnant=dto.is_pregnant,
                is_lactating=dto.is_lactating,
                no_night_shift=dto.no_night_shift,
                is_recovery=dto.is_recovery,
                recovery_until=dto.recovery_until,
                is_float_pool=dto.is_float_pool,
                commute_minutes=dto.commute_minutes,
                recent_urgent_cover_cnt=dto.recent_urgent_cover_cnt,
                ledger_balance_hours=dto.ledger_balance_hours,
                care_tags=dto.care_tags(policy),
                head_nurse_notes=p.head_nurse_notes,
            )
        )
    return items


@router.post("/nurses", response_model=NurseProfileManageItem)
def create_nurse(
    body: NurseCreateRequest,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> NurseProfileManageItem:
    if db.scalar(select(User).where(User.employee_no == body.employee_no.strip())) is not None:
        raise HTTPException(status_code=409, detail="该工号已存在")

    u = User(
        employee_no=body.employee_no.strip(),
        password_hash=hash_password(body.password),
        full_name=body.full_name.strip(),
        phone=body.phone,
        role="NURSE",
        dept_id=current_user.dept_id,
    )
    db.add(u)
    db.flush()
    p = NurseProfile(user_id=u.id, updated_by=current_user.id, **body.profile.model_dump())
    db.add(p)
    db.add(ScheduleAuditLog(dept_id=current_user.dept_id, actor_id=current_user.id, action="CREATE_NURSE", target_type="user", target_id=u.id, detail={"employee_no": u.employee_no}))
    db.commit()

    all_items = list_dept_nurses(current_user=current_user, db=db)
    return next(i for i in all_items if i.user_id == u.id)


@router.put("/nurses/{nurse_id}/profile", response_model=NurseProfileManageItem)
def update_nurse_profile(
    nurse_id: int,
    body: NurseProfileUpdate,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> NurseProfileManageItem:
    user = db.get(User, nurse_id)
    if user is None or user.dept_id != current_user.dept_id or user.role != "NURSE":
        raise HTTPException(status_code=404, detail="本病区未找到该护士")
    prof = db.get(NurseProfile, nurse_id)
    if prof is None:
        raise HTTPException(status_code=404, detail="护士画像不存在")

    for k, v in body.model_dump().items():
        setattr(prof, k, v)
    prof.updated_by = current_user.id
    db.add(ScheduleAuditLog(dept_id=current_user.dept_id, actor_id=current_user.id, action="UPDATE_PROFILE", target_type="nurse_profile", target_id=nurse_id, detail=body.model_dump(mode="json")))
    db.commit()

    all_items = list_dept_nurses(current_user=current_user, db=db)
    return next(i for i in all_items if i.user_id == nurse_id)


@router.post("/nurses/{nurse_id}/unavailability")
def add_nurse_unavailability(
    nurse_id: int,
    body: UnavailabilityCreate,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    user = db.get(User, nurse_id)
    if user is None or user.dept_id != current_user.dept_id:
        raise HTTPException(status_code=404, detail="护士不存在")
    existing = db.scalar(
        select(NurseUnavailability).where(
            NurseUnavailability.nurse_id == nurse_id,
            NurseUnavailability.target_date == body.target_date,
            NurseUnavailability.shift_code == body.shift_code,
        )
    )
    if existing:
        existing.reason_type = body.reason_type
        existing.is_hard_constraint = body.is_hard_constraint
    else:
        db.add(
            NurseUnavailability(
                nurse_id=nurse_id,
                target_date=body.target_date,
                shift_code=body.shift_code,
                reason_type=body.reason_type,
                is_hard_constraint=body.is_hard_constraint,
                approved_by=current_user.id,
            )
        )
    db.commit()
    return {"ok": True}


# ==================== 3. 智能排班、手工微调与双维审查 ====================
@router.get("/plans")
def list_schedule_plans(
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> list[dict]:
    plans = db.scalars(
        select(SchedulePlan)
        .where(SchedulePlan.dept_id == current_user.dept_id)
        .order_by(SchedulePlan.created_at.desc())
    ).all()
    return [
        {
            "id": p.id,
            "plan_name": p.plan_name,
            "start_date": p.start_date.isoformat(),
            "end_date": p.end_date.isoformat(),
            "status": p.status,
            "dept_version_hash": p.dept_version_hash,
            "last_audit_score": p.last_audit_score,
            "last_audit_passed": p.last_audit_passed,
            "published_at": p.published_at.isoformat() if p.published_at else None,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in plans
    ]


@router.post("/plans/generate")
def generate_new_plan(
    body: GeneratePlanRequest,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    if body.end_date < body.start_date:
        raise HTTPException(status_code=400, detail="结束日期不能早于开始日期")
    if (body.end_date - body.start_date).days > 31:
        raise HTTPException(status_code=400, detail="单次排班周期最长支持 31 天")

    with dept_lock_manager.acquire(current_user.dept_id):
        dept = db.get(Department, current_user.dept_id)
        policy = load_dept_policy(dept)  # type: ignore[arg-type]
        templates = load_shift_templates(db, current_user.dept_id)
        nurses_dto = load_dept_nurses(db, current_user.dept_id)
        unavails = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], body.start_date, body.end_date)

        # Load previous cycle's last 2 days as cross-period boundary guard
        prev_start = body.start_date - timedelta(days=2)
        prev_end = body.start_date - timedelta(days=1)
        prev_rows = db.scalars(
            select(ScheduleSlot).where(
                ScheduleSlot.dept_id == current_user.dept_id,
                ScheduleSlot.status == "ACTIVE",
                ScheduleSlot.shift_date >= prev_start,
                ScheduleSlot.shift_date <= prev_end,
            )
        ).all()
        prev_boundary = [
            SlotDTO(
                nurse_id=r.nurse_id,
                shift_date=r.shift_date,
                shift_code=r.shift_code,  # type: ignore[arg-type]
                slot_id=r.id,
                status=r.status,
            )
            for r in prev_rows
        ]

        gen = generate_schedule(
            nurses=nurses_dto,
            start_date=body.start_date,
            end_date=body.end_date,
            policy=policy,
            templates=templates,
            unavailabilities=unavails,
            prev_boundary_slots=prev_boundary,
            max_time_seconds=body.max_time_seconds,
        )
        if gen.status not in ("OPTIMAL", "FEASIBLE"):
            raise HTTPException(status_code=422, detail=gen.message)

        plan = SchedulePlan(
            dept_id=current_user.dept_id,
            plan_name=body.plan_name,
            start_date=body.start_date,
            end_date=body.end_date,
            status="DRAFT",
            created_by=current_user.id,
        )
        db.add(plan)
        db.flush()

        for sl in gen.slots:
            db.add(
                ScheduleSlot(
                    plan_id=plan.id,
                    dept_id=current_user.dept_id,
                    nurse_id=sl.nurse_id,
                    shift_date=sl.shift_date,
                    shift_code=sl.shift_code,
                    status="ACTIVE",
                    source_type="AUTO",
                )
            )
        db.flush()
        refresh_plan_snapshot_hash(db, plan)

        # Immediately run dual-dimension validity + humanity audit
        report = audit_schedule(nurses_dto, gen.slots, body.start_date, body.end_date, policy=policy, templates=templates, unavailabilities=unavails)
        save_audit_report(db, plan, report, triggered_by=current_user.id)
        db.add(ScheduleAuditLog(dept_id=current_user.dept_id, actor_id=current_user.id, action="GENERATE_PLAN", target_type="schedule_plan", target_id=plan.id, detail={"solve_ms": gen.solve_time_ms, "grade": report.grade, "score": report.humanity_score}))
        db.commit()

        return {
            "plan_id": plan.id,
            "solver_status": gen.status,
            "solve_time_ms": gen.solve_time_ms,
            "message": gen.message,
            "audit": serialize_audit_report(report),
        }


@router.get("/plans/{plan_id}")
def get_plan_detail(
    plan_id: int,
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> dict:
    plan = db.get(SchedulePlan, plan_id)
    if plan is None or plan.dept_id != current_user.dept_id:
        raise HTTPException(status_code=404, detail="排班计划不存在")

    slots = db.scalars(
        select(ScheduleSlot)
        .where(ScheduleSlot.plan_id == plan.id, ScheduleSlot.status.in_(["ACTIVE", "REST_APPROVED"]))
        .order_by(ScheduleSlot.shift_date.asc(), ScheduleSlot.shift_code.asc(), ScheduleSlot.nurse_id.asc())
    ).all()
    nurses_map = {
        u.id: u
        for u in db.scalars(select(User).where(User.dept_id == current_user.dept_id, User.role == "NURSE")).all()
    }
    latest_audit = db.scalar(
        select(AuditReportRecord)
        .where(AuditReportRecord.plan_id == plan.id)
        .order_by(AuditReportRecord.created_at.desc())
        .limit(1)
    )

    return {
        "plan": {
            "id": plan.id,
            "plan_name": plan.plan_name,
            "start_date": plan.start_date.isoformat(),
            "end_date": plan.end_date.isoformat(),
            "status": plan.status,
            "dept_version_hash": plan.dept_version_hash,
            "last_audit_score": plan.last_audit_score,
            "last_audit_passed": plan.last_audit_passed,
            "published_at": plan.published_at.isoformat() if plan.published_at else None,
        },
        "slots": [
            {
                "id": s.id,
                "nurse_id": s.nurse_id,
                "nurse_name": nurses_map[s.nurse_id].full_name if s.nurse_id in nurses_map else "",
                "shift_date": s.shift_date.isoformat(),
                "shift_code": s.shift_code,
                "status": s.status,
                "is_locked": s.is_locked,
                "source_type": s.source_type,
                "version": s.version,
            }
            for s in slots
        ],
        "latest_audit": {
            "is_valid": latest_audit.is_valid,
            "hard_violation_cnt": latest_audit.hard_violation_cnt,
            "warning_cnt": latest_audit.warning_cnt,
            "humanity_score": latest_audit.humanity_score,
            "grade": latest_audit.grade,
            "dimension_scores": latest_audit.dimension_scores,
            "violations": latest_audit.violations,
            "nurse_wellbeing": latest_audit.nurse_wellbeing,
            "suggestions": latest_audit.suggestions,
        } if latest_audit else None,
    }


@router.patch("/slots/{slot_id}")
def update_slot_manually(
    slot_id: int,
    body: SlotManualUpdateRequest,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    """Head Nurse manual edit/lock with Optimistic Concurrency Control (version CAS)."""
    with dept_lock_manager.acquire(current_user.dept_id):
        slot = db.get(ScheduleSlot, slot_id)
        if slot is None or slot.dept_id != current_user.dept_id:
            raise HTTPException(status_code=404, detail="班次槽位不存在")
        if slot.version != body.expected_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"并发版本冲突：该班次已被他人修改（当前版本 v{slot.version}，请刷新后重试）",
            )

        if body.nurse_id is not None:
            target_u = db.get(User, body.nurse_id)
            if target_u is None or target_u.dept_id != current_user.dept_id or target_u.role != "NURSE":
                raise HTTPException(status_code=400, detail="目标护士无效")
            slot.nurse_id = body.nurse_id
            slot.source_type = "MANUAL"
        if body.shift_code is not None:
            slot.shift_code = body.shift_code
            slot.source_type = "MANUAL"
        if body.is_locked is not None:
            slot.is_locked = body.is_locked

        slot.version += 1
        plan = db.get(SchedulePlan, slot.plan_id)
        db.flush()
        refresh_plan_snapshot_hash(db, plan)  # type: ignore[arg-type]

        # Re-audit automatically so Head Nurse gets instant feedback on whether manual edit broke any hard/humanity rule
        dept = db.get(Department, current_user.dept_id)
        policy = load_dept_policy(dept)  # type: ignore[arg-type]
        templates = load_shift_templates(db, current_user.dept_id)
        nurses_dto = load_dept_nurses(db, current_user.dept_id)
        slots_dto = load_plan_slots_dto(db, plan.id)  # type: ignore[union-attr]
        unavails = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], plan.start_date, plan.end_date)  # type: ignore[union-attr]
        report = audit_schedule(nurses_dto, slots_dto, plan.start_date, plan.end_date, policy=policy, templates=templates, unavailabilities=unavails)  # type: ignore[union-attr]
        save_audit_report(db, plan, report, triggered_by=current_user.id)  # type: ignore[arg-type]
        db.commit()

        return {"ok": True, "slot_version": slot.version, "audit": serialize_audit_report(report)}


@router.post("/plans/{plan_id}/mutual-swap/recommend")
def recommend_non_degrading_mutual_swaps(
    plan_id: int,
    body: MutualSwapRecommendRequest,
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> dict:
    """
    Given a nurse's slot she wants to swap away (`source_slot_id`), scan ONLY valid
    2-nurse counterparts (never disturbing the other 16 nurses) and recommend:
    1. BLOCK_2DAY swaps (swap whole 2-day consecutive work blocks -> preserves 100% "上2休2"!)
    2. SINGLE_DAY swaps (0 hard violations, ranked by same shift type & highest post-swap score!)
    """
    plan = db.get(SchedulePlan, plan_id)
    if plan is None or plan.dept_id != current_user.dept_id:
        raise HTTPException(status_code=404, detail="排班计划不存在")

    src_row = db.get(ScheduleSlot, body.source_slot_id)
    if src_row is None or src_row.plan_id != plan.id or src_row.status != "ACTIVE":
        raise HTTPException(status_code=404, detail="目标班次不存在或已失效")

    dept = db.get(Department, current_user.dept_id)
    policy = load_dept_policy(dept)  # type: ignore[arg-type]
    templates = load_shift_templates(db, current_user.dept_id)
    nurses_dto = load_dept_nurses(db, current_user.dept_id)
    nurse_map = {n.nurse_id: n for n in nurses_dto}
    all_slots_dto = load_plan_slots_dto(db, plan.id)
    unavails = load_unavailabilities(db, list(nurse_map.keys()), plan.start_date, plan.end_date)

    before_audit = audit_schedule(
        nurses_dto, all_slots_dto, plan.start_date, plan.end_date,
        policy=policy, templates=templates, unavailabilities=unavails,
    )
    src_nurse = nurse_map[src_row.nurse_id]

    by_nurse: dict[int, list[SlotDTO]] = {}
    for sl in all_slots_dto:
        by_nurse.setdefault(sl.nurse_id, []).append(sl)

    def _eval_swap_pairs(pairs: list[tuple[SlotDTO, SlotDTO]]) -> tuple[list[str], float, str]:
        mapping: dict[int, int] = {}
        involved_nurses: set[int] = set()
        affected_ds: set[tuple[date, str]] = set()
        for a, b in pairs:
            if a.slot_id is None or b.slot_id is None:
                return ["无效槽位"], 0.0, "FAIL"
            mapping[a.slot_id] = b.nurse_id
            mapping[b.slot_id] = a.nurse_id
            involved_nurses.add(a.nurse_id)
            involved_nurses.add(b.nurse_id)
            affected_ds.add((a.shift_date, a.shift_code))
            affected_ds.add((b.shift_date, b.shift_code))

        sim = [
            SlotDTO(
                nurse_id=mapping.get(s.slot_id, s.nurse_id),  # type: ignore[arg-type]
                shift_date=s.shift_date,
                shift_code=s.shift_code,
                slot_id=s.slot_id,
                status=s.status,
                is_locked=True if s.slot_id in mapping else s.is_locked,
                source_type="MUTUAL_SWAP" if s.slot_id in mapping else s.source_type,
            )
            for s in all_slots_dto
        ]
        errs: list[str] = []
        for nid in involved_nurses:
            ns = [s for s in sim if s.nurse_id == nid and s.status == "ACTIVE"]
            errs.extend(check_nurse_window_constraints(nurse_map[nid], ns, policy, unavails))
            if errs:
                return errs, 0.0, "FAIL"
        for sd, sc in affected_ds:
            team = [nurse_map[s.nurse_id] for s in sim if s.shift_date == sd and s.shift_code == sc and s.nurse_id in nurse_map]
            errs.extend(check_shift_composition(sd, sc, team, templates))  # type: ignore[arg-type]
            if errs:
                return errs, 0.0, "FAIL"

        after = audit_schedule(
            nurses_dto, sim, plan.start_date, plan.end_date,
            policy=policy, templates=templates, unavailabilities=unavails,
        )
        return [], after.humanity_score, after.grade

    src_dto = next(s for s in all_slots_dto if s.slot_id == src_row.id)
    recommendations: list[dict] = []

    # 1. Check 2-day whole-block swap opportunities (best way to preserve pure "上2休2"!)
    a_slots = sorted(by_nurse.get(src_row.nurse_id, []), key=lambda s: s.shift_date)
    a_partner = next(
        (s for s in a_slots if abs((s.shift_date - src_row.shift_date).days) == 1),
        None,
    )
    if a_partner is not None:
        a_block = sorted([src_dto, a_partner], key=lambda s: s.shift_date)
        seen_b_blocks: set[tuple[int, date]] = set()
        for b_nid, b_list in by_nurse.items():
            if b_nid == src_row.nurse_id:
                continue
            b_sorted = sorted(b_list, key=lambda s: s.shift_date)
            for idx in range(len(b_sorted) - 1):
                b1, b2 = b_sorted[idx], b_sorted[idx + 1]
                if (b2.shift_date - b1.shift_date).days != 1:
                    continue
                if b1.shift_date in (a_block[0].shift_date, a_block[1].shift_date) or b2.shift_date in (a_block[0].shift_date, a_block[1].shift_date):
                    continue
                if (b_nid, b1.shift_date) in seen_b_blocks:
                    continue
                seen_b_blocks.add((b_nid, b1.shift_date))
                # Prioritize same shift code blocks
                same_shift = (a_block[0].shift_code == b1.shift_code and a_block[1].shift_code == b2.shift_code)
                if not same_shift:
                    continue
                errs, sc_after, gr_after = _eval_swap_pairs([(a_block[0], b1), (a_block[1], b2)])
                if not errs:
                    bn = nurse_map[b_nid]
                    recommendations.append({
                        "swap_type": "BLOCK_2DAY",
                        "badge": "整块2连班对调 · 完美保上2休2",
                        "title": f"与 {bn.full_name}({bn.nursing_level}) 整块对调 {b1.shift_date.strftime('%m-%d')}~{b2.shift_date.strftime('%m-%d')} {SHIFT_CN[b1.shift_code]}",
                        "detail": (
                            f"{src_nurse.full_name}({a_block[0].shift_date.strftime('%m-%d')}~{a_block[1].shift_date.strftime('%m-%d')}) "
                            f"↔ {bn.full_name}({b1.shift_date.strftime('%m-%d')}~{b2.shift_date.strftime('%m-%d')})，两人均保持完整连上2天休2天，其余16人0变动"
                        ),
                        "slot_ids": [],
                        "swap_pairs": [[a_block[0].slot_id, b1.slot_id], [a_block[1].slot_id, b2.slot_id]],
                        "before_score": before_audit.humanity_score,
                        "after_score": sc_after,
                        "after_grade": gr_after,
                        "score_delta": round(sc_after - before_audit.humanity_score, 1),
                        "same_shift": True,
                        "day_distance": abs((b1.shift_date - a_block[0].shift_date).days),
                    })
                    if len(recommendations) >= 3:
                        break
            if len(recommendations) >= 3:
                break

    # 2. Single-day optimal swaps (ranked by same shift type, highest post-swap score, nearest date)
    single_cands: list[dict] = []
    for cand in all_slots_dto:
        if cand.nurse_id == src_row.nurse_id or cand.shift_date == src_row.shift_date:
            continue
        same_shift = cand.shift_code == src_row.shift_code
        # Quick pre-filter: avoid scanning mismatched shifts if we already have plenty of same-shift matches
        if not same_shift and len(single_cands) >= 6:
            continue
        errs, sc_after, gr_after = _eval_swap_pairs([(src_dto, cand)])
        if errs:
            continue
        bn = nurse_map[cand.nurse_id]
        single_cands.append({
            "swap_type": "SINGLE_DAY",
            "badge": "单日同班优选 · 不降分" if same_shift else "单日跨班合规",
            "title": f"与 {bn.full_name}({bn.nursing_level}) 对调 {cand.shift_date.strftime('%m-%d')} {SHIFT_CN[cand.shift_code]}",
            "detail": (
                f"{src_nurse.full_name}({src_row.shift_date.strftime('%m-%d')} {SHIFT_CN[src_row.shift_code]}) "
                f"↔ {bn.full_name}({cand.shift_date.strftime('%m-%d')} {SHIFT_CN[cand.shift_code]})，0硬违规，其余16人0变动"
            ),
            "slot_ids": [src_dto.slot_id, cand.slot_id],
            "swap_pairs": None,
            "before_score": before_audit.humanity_score,
            "after_score": sc_after,
            "after_grade": gr_after,
            "score_delta": round(sc_after - before_audit.humanity_score, 1),
            "same_shift": same_shift,
            "day_distance": abs((cand.shift_date - src_row.shift_date).days),
        })

    single_cands.sort(key=lambda x: (x["same_shift"], x["after_score"], -x["day_distance"]), reverse=True)
    combined = recommendations[:3] + single_cands[: max(1, body.max_results - len(recommendations[:3]))]

    return {
        "source_slot": {
            "slot_id": src_row.id,
            "nurse_name": src_nurse.full_name,
            "shift_date": src_row.shift_date.isoformat(),
            "shift_code": src_row.shift_code,
            "shift_name": SHIFT_CN[src_row.shift_code],
        },
        "before_score": before_audit.humanity_score,
        "before_grade": before_audit.grade,
        "recommendations": combined[: body.max_results],
    }


@router.post("/plans/{plan_id}/mutual-swap")
def execute_mutual_swap(
    plan_id: int,
    body: MutualSwapRequest,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    """
    Atomic 2-nurse mutual swap, N-nurse cyclic rotation, OR 2-day whole-block swap (`swap_pairs`).
    - Does NOT touch any other nurse in the published schedule!
    - Supports `dry_run=True` sandbox pre-check (verifies 16h rest, <=2 consecutive days,
      seniority/capability/mentor composition, pregnant/no-night red lines, and before/after score).
    - On commit (`dry_run=False`), atomically swaps all selected slots in one DB transaction,
      locks them, bumps snapshot hash, notifies all involved nurses, and writes audit logs.
    """
    with dept_lock_manager.acquire(current_user.dept_id):
        plan = db.get(SchedulePlan, plan_id)
        if plan is None or plan.dept_id != current_user.dept_id:
            raise HTTPException(status_code=404, detail="排班计划不存在")

        slot_rows: list[ScheduleSlot] = []
        new_nurse_ids: list[int] = []

        if body.swap_pairs:
            # Whole-block multi-pair swap mode: each [id1, id2] swaps their nurses atomically
            flat_ids: list[int] = []
            for pair in body.swap_pairs:
                if len(pair) != 2 or pair[0] == pair[1]:
                    raise HTTPException(status_code=400, detail="整块对调参数格式无效")
                flat_ids.extend(pair)
            if len(set(flat_ids)) != len(flat_ids):
                raise HTTPException(status_code=400, detail="整块对调不能包含重复班次槽位")

            for pair in body.swap_pairs:
                r1 = db.get(ScheduleSlot, pair[0])
                r2 = db.get(ScheduleSlot, pair[1])
                if r1 is None or r2 is None or r1.plan_id != plan.id or r2.plan_id != plan.id or r1.status != "ACTIVE" or r2.status != "ACTIVE":
                    raise HTTPException(status_code=404, detail="整块对调包含无效或已失效班次")
                if r1.nurse_id == r2.nurse_id:
                    raise HTTPException(status_code=400, detail="对调班次必须属于不同护士")
                slot_rows.extend([r1, r2])
                new_nurse_ids.extend([r2.nurse_id, r1.nurse_id])
        else:
            if len(body.slot_ids) < 2:
                raise HTTPException(status_code=400, detail="请至少选择 2 个班次进行协议换班")
            if len(set(body.slot_ids)) != len(body.slot_ids):
                raise HTTPException(status_code=400, detail="不能选择重复的班次槽位")
            for sid in body.slot_ids:
                row = db.get(ScheduleSlot, sid)
                if row is None or row.plan_id != plan.id or row.status != "ACTIVE":
                    raise HTTPException(status_code=404, detail=f"班次槽位 #{sid} 不存在或已失效")
                slot_rows.append(row)
            orig_ids_check = [r.nurse_id for r in slot_rows]
            if len(set(orig_ids_check)) != len(orig_ids_check):
                raise HTTPException(status_code=400, detail="协议换班所选班次必须属于不同的护士")
            k = len(slot_rows)
            new_nurse_ids = [orig_ids_check[(i - 1) % k] for i in range(k)]

        orig_nurse_ids = [r.nurse_id for r in slot_rows]
        involved_nurse_set = set(orig_nurse_ids) | set(new_nurse_ids)

        dept = db.get(Department, current_user.dept_id)
        policy = load_dept_policy(dept)  # type: ignore[arg-type]
        templates = load_shift_templates(db, current_user.dept_id)
        nurses_dto = load_dept_nurses(db, current_user.dept_id)
        nurse_map = {n.nurse_id: n for n in nurses_dto}
        all_slots_dto = load_plan_slots_dto(db, plan.id)
        unavails = load_unavailabilities(db, list(nurse_map.keys()), plan.start_date, plan.end_date)

        before_audit = audit_schedule(nurses_dto, all_slots_dto, plan.start_date, plan.end_date, policy=policy, templates=templates, unavailabilities=unavails)

        # Simulate swap in memory without touching any other nurse
        swap_mapping = {slot_rows[i].id: new_nurse_ids[i] for i in range(len(slot_rows))}
        sim_slots = [
            SlotDTO(
                nurse_id=swap_mapping.get(s.slot_id, s.nurse_id),  # type: ignore[arg-type]
                shift_date=s.shift_date,
                shift_code=s.shift_code,
                slot_id=s.slot_id,
                status=s.status,
                is_locked=True if s.slot_id in swap_mapping else s.is_locked,
                source_type="MUTUAL_SWAP" if s.slot_id in swap_mapping else s.source_type,
            )
            for s in all_slots_dto
        ]

        # Validate involved nurses & affected shift teams (HARD CONSTRAINTS NEVER WAIVED)
        hard_errors: list[str] = []
        for nid in involved_nurse_set:
            n_slots = [s for s in sim_slots if s.nurse_id == nid and s.status == "ACTIVE"]
            hard_errors.extend(check_nurse_window_constraints(nurse_map[nid], n_slots, policy, unavails))

        affected_day_shifts = {(r.shift_date, r.shift_code) for r in slot_rows}
        for sd, sc in affected_day_shifts:
            team = [nurse_map[s.nurse_id] for s in sim_slots if s.shift_date == sd and s.shift_code == sc and s.nurse_id in nurse_map]
            hard_errors.extend(check_shift_composition(sd, sc, team, templates))  # type: ignore[arg-type]

        after_audit = audit_schedule(nurses_dto, sim_slots, plan.start_date, plan.end_date, policy=policy, templates=templates, unavailabilities=unavails)

        preview_items = []
        for i, r in enumerate(slot_rows):
            old_n = nurse_map[orig_nurse_ids[i]]
            new_n = nurse_map[new_nurse_ids[i]]
            preview_items.append({
                "slot_id": r.id,
                "shift_date": r.shift_date.isoformat(),
                "shift_code": r.shift_code,
                "shift_name": SHIFT_CN.get(r.shift_code, r.shift_code),
                "from_nurse_id": old_n.nurse_id,
                "from_nurse_name": old_n.full_name,
                "to_nurse_id": new_n.nurse_id,
                "to_nurse_name": new_n.full_name,
            })

        if body.dry_run:
            return {
                "dry_run": True,
                "can_execute": len(hard_errors) == 0,
                "hard_errors": hard_errors,
                "before_score": before_audit.humanity_score,
                "after_score": after_audit.humanity_score,
                "before_grade": before_audit.grade,
                "after_grade": after_audit.grade,
                "swap_preview": preview_items,
            }

        if hard_errors and not body.force:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"协议换班预检未通过（将产生临床安全冲突）：{'；'.join(hard_errors[:3])}",
            )

        # Atomic DB commit: update all selected slots in a single transaction + lock them
        for i, r in enumerate(slot_rows):
            r.nurse_id = new_nurse_ids[i]
            r.source_type = "MUTUAL_SWAP"
            r.is_locked = True
            r.version += 1

        db.flush()
        refresh_plan_snapshot_hash(db, plan)
        save_audit_report(db, plan, after_audit, triggered_by=current_user.id)

        # Notify every participating nurse clearly (grouped per nurse)
        for nid in involved_nurse_set:
            gained = [f"{slot_rows[i].shift_date} {SHIFT_CN.get(slot_rows[i].shift_code, '')}" for i in range(len(slot_rows)) if new_nurse_ids[i] == nid]
            gave = [f"{slot_rows[i].shift_date} {SHIFT_CN.get(slot_rows[i].shift_code, '')}" for i in range(len(slot_rows)) if orig_nurse_ids[i] == nid]
            enqueue_notification(
                db=db,
                recipient_id=nid,
                event_type="MUTUAL_SWAP_CONFIRMED",
                title=f"协议换班已生效（共 {len(gained)} 个班次）",
                payload={
                    "message": f"护士长已确认您的协议换班：原【{'、'.join(gave)}】已调整为【{'、'.join(gained)}】（已锁定，不影响其他同事）。",
                    "remark": body.remark,
                },
            )

        db.add(
            ScheduleAuditLog(
                dept_id=current_user.dept_id,
                actor_id=current_user.id,
                action="MUTUAL_SWAP",
                target_type="schedule_plan",
                target_id=plan.id,
                detail={"remark": body.remark, "swaps": preview_items, "after_score": after_audit.humanity_score},
            )
        )
        db.commit()

        return {
            "dry_run": False,
            "ok": True,
            "before_score": before_audit.humanity_score,
            "after_score": after_audit.humanity_score,
            "after_grade": after_audit.grade,
            "swap_preview": preview_items,
            "audit": serialize_audit_report(after_audit),
        }


@router.post("/plans/{plan_id}/audit")
def run_plan_audit(
    plan_id: int,
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> dict:
    plan = db.get(SchedulePlan, plan_id)
    if plan is None or plan.dept_id != current_user.dept_id:
        raise HTTPException(status_code=404, detail="排班计划不存在")
    dept = db.get(Department, current_user.dept_id)
    policy = load_dept_policy(dept)  # type: ignore[arg-type]
    templates = load_shift_templates(db, current_user.dept_id)
    nurses_dto = load_dept_nurses(db, current_user.dept_id)
    slots_dto = load_plan_slots_dto(db, plan.id)
    unavails = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], plan.start_date, plan.end_date)

    report = audit_schedule(nurses_dto, slots_dto, plan.start_date, plan.end_date, policy=policy, templates=templates, unavailabilities=unavails)
    save_audit_report(db, plan, report, triggered_by=current_user.id)
    db.commit()
    return serialize_audit_report(report)


@router.get("/plans/{plan_id}/export-excel")
def export_plan_excel(
    plan_id: int,
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> Response:
    """Export print-ready A4 landscape bulletin-board Excel (.xlsx) with schedule matrix & humanity audit sheet."""
    plan = db.get(SchedulePlan, plan_id)
    if plan is None or plan.dept_id != current_user.dept_id:
        raise HTTPException(status_code=404, detail="排班计划不存在")

    dept = db.get(Department, current_user.dept_id)
    policy = load_dept_policy(dept)  # type: ignore[arg-type]
    templates = load_shift_templates(db, current_user.dept_id)
    nurses_dto = load_dept_nurses(db, current_user.dept_id)
    unavails = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], plan.start_date, plan.end_date)

    # Load both ACTIVE and REST_APPROVED slots for bulletin-board clarity
    slot_rows = db.scalars(
        select(ScheduleSlot)
        .where(ScheduleSlot.plan_id == plan.id, ScheduleSlot.status.in_(["ACTIVE", "REST_APPROVED"]))
        .order_by(ScheduleSlot.shift_date.asc(), ScheduleSlot.nurse_id.asc())
    ).all()
    all_slots = [
        SlotDTO(
            nurse_id=r.nurse_id,
            shift_date=r.shift_date,
            shift_code=r.shift_code,  # type: ignore[arg-type]
            slot_id=r.id,
            status=r.status,
            is_locked=r.is_locked,
            source_type=r.source_type,
        )
        for r in slot_rows
    ]
    active_slots = [s for s in all_slots if s.status == "ACTIVE"]
    report = audit_schedule(nurses_dto, active_slots, plan.start_date, plan.end_date, policy=policy, templates=templates, unavailabilities=unavails)

    xlsx_bytes = build_schedule_excel_bytes(
        dept_name=dept.name if dept else "病区",
        plan_name=plan.plan_name,
        start_date=plan.start_date,
        end_date=plan.end_date,
        plan_status=plan.status,
        nurses=nurses_dto,
        slots=all_slots,
        policy=policy,
        audit_report=report,
    )

    filename = f"{dept.name if dept else '病区'}_排班表_{plan.start_date.isoformat()}_{plan.end_date.isoformat()}.xlsx"
    encoded_name = quote(filename)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"schedule_{plan.id}.xlsx\"; filename*=UTF-8''{encoded_name}",
        },
    )


@router.post("/plans/{plan_id}/publish")
def publish_plan(
    plan_id: int,
    force: bool = Query(False),
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    with dept_lock_manager.acquire(current_user.dept_id):
        plan = db.get(SchedulePlan, plan_id)
        if plan is None or plan.dept_id != current_user.dept_id:
            raise HTTPException(status_code=404, detail="排班计划不存在")

        # Mandatory pre-publish audit gate
        audit_dict = run_plan_audit(plan_id=plan_id, current_user=current_user, db=db)
        if not audit_dict["is_valid"] and not force:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"排班审查未通过：存在 {audit_dict['hard_violation_cnt']} 项临床硬违规，已阻断发布。请先修复冲突项。",
            )

        plan.status = "PUBLISHED"
        plan.published_at = utcnow()
        nurses = db.scalars(select(User).where(User.dept_id == current_user.dept_id, User.role == "NURSE", User.is_active == True)).all()  # noqa: E712
        for n in nurses:
            enqueue_notification(
                db=db,
                recipient_id=n.id,
                event_type="PLAN_PUBLISHED",
                title=f"新排班表已发布：{plan.plan_name}",
                payload={"plan_id": plan.id, "start_date": plan.start_date.isoformat(), "end_date": plan.end_date.isoformat()},
            )
        db.commit()
        return {"ok": True, "status": plan.status, "audit": audit_dict}


# ==================== 4. 突发请假实时接警与原子化并发审批 ====================
@router.get("/swap-requests")
def list_dept_swap_requests(
    status_filter: str | None = Query(None, alias="status"),
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> list[dict]:
    stmt = (
        select(SwapRequest)
        .where(SwapRequest.dept_id == current_user.dept_id)
        .order_by(SwapRequest.created_at.desc())
    )
    if status_filter:
        stmt = stmt.where(SwapRequest.status == status_filter)
    reqs = db.scalars(stmt).all()
    users_map = {u.id: u for u in db.scalars(select(User).where(User.dept_id == current_user.dept_id)).all()}
    plans_map = {p.id: p for p in db.scalars(select(SchedulePlan).where(SchedulePlan.dept_id == current_user.dept_id)).all()}

    out: list[dict] = []
    for r in reqs:
        slot = db.get(ScheduleSlot, r.target_slot_id)
        plan = plans_map.get(r.plan_id)
        is_stale = bool(plan and r.snapshot_hash and plan.dept_version_hash != r.snapshot_hash and r.status in ("CALCULATED", "NO_SOLUTION"))
        applicant_name = users_map[r.applicant_id].full_name if r.applicant_id in users_map else ""
        voice_text = (
            build_privacy_safe_voice_prompt(applicant_name, slot.shift_date, slot.shift_code, r.urgency_level)
            if slot
            else f"{applicant_name}请假，请查收。"
        )
        out.append(
            {
                "id": r.id,
                "plan_id": r.plan_id,
                "applicant_id": r.applicant_id,
                "applicant_name": applicant_name,
                "target_slot_id": r.target_slot_id,
                "target_date": slot.shift_date.isoformat() if slot else None,
                "target_shift_code": slot.shift_code if slot else None,
                "target_shift_name": SHIFT_CN.get(slot.shift_code, "") if slot else "",
                "urgency_level": r.urgency_level,
                "reason": r.reason,
                "voice_text": voice_text,
                "status": r.status,
                "is_snapshot_stale": is_stale,
                "candidate_plans": r.candidate_plans,
                "selected_plan_idx": r.selected_plan_idx,
                "review_comment": r.review_comment,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
            }
        )
    return out


@router.post("/swap-requests/{swap_id}/recalculate")
def recalculate_swap_candidates(
    swap_id: int,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    """Recompute fresh Top-3 replacement plans when underlying schedule changed (stale snapshot)."""
    with dept_lock_manager.acquire(current_user.dept_id):
        req = db.get(SwapRequest, swap_id)
        if req is None or req.dept_id != current_user.dept_id:
            raise HTTPException(status_code=404, detail="申请不存在")
        if req.status not in ("PENDING", "CALCULATED", "NO_SOLUTION"):
            raise HTTPException(status_code=400, detail="当前状态不可重算")

        slot = db.get(ScheduleSlot, req.target_slot_id)
        plan = db.get(SchedulePlan, req.plan_id)
        dept = db.get(Department, current_user.dept_id)
        policy = load_dept_policy(dept)  # type: ignore[arg-type]
        templates = load_shift_templates(db, current_user.dept_id)
        nurses_dto = load_dept_nurses(db, current_user.dept_id)
        all_slots_dto = load_plan_slots_dto(db, plan.id)  # type: ignore[union-attr]
        unavails = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], plan.start_date, plan.end_date)  # type: ignore[union-attr]

        applicant_dto = next(n for n in nurses_dto if n.nurse_id == req.applicant_id)
        target_slot_dto = next((s for s in all_slots_dto if s.slot_id == slot.id), None)  # type: ignore[union-attr]
        if target_slot_dto is None:
            raise HTTPException(status_code=409, detail="目标班次已失效")

        new_plans = compute_emergency_swap_plans(
            applicant=applicant_dto,
            target_slot=target_slot_dto,
            nurses=nurses_dto,
            all_slots=all_slots_dto,
            plan_start_date=plan.start_date,  # type: ignore[union-attr]
            plan_end_date=plan.end_date,  # type: ignore[union-attr]
            policy=policy,
            templates=templates,
            unavailabilities=unavails,
            urgency_level=req.urgency_level,
            max_plans=3,
        )
        req.candidate_plans = [serialize_swap_plan(p) for p in new_plans]
        req.snapshot_hash = plan.dept_version_hash  # type: ignore[union-attr]
        req.status = "CALCULATED" if any(p.alert_level == "GREEN" for p in new_plans) else "NO_SOLUTION"
        req.version += 1
        db.commit()
        return {"ok": True, "status": req.status, "candidate_plans": req.candidate_plans}


@router.post("/swap-requests/{swap_id}/approve")
def approve_swap_request(
    swap_id: int,
    body: SwapApproveRequest,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    """
    Concurrency-safe atomic emergency swap approval:
    1. Acquire department mutex lock (prevents concurrent double-assignment of the same cover nurse).
    2. Guard idempotent state transition (only CALCULATED / NO_SOLUTION can become APPROVED).
    3. Verify snapshot hash + run post-check sliding-window validator if snapshot drifted.
    4. Atomically apply slot mutations (relieve applicant -> rest, assign cover, assign makeup/comp-off),
       record double-entry NurseWorkLedger, bump urgent cover counter, enqueue Outbox notifications,
       and refresh plan snapshot hash & audit score.
    """
    with dept_lock_manager.acquire(current_user.dept_id):
        req = db.get(SwapRequest, swap_id)
        if req is None or req.dept_id != current_user.dept_id:
            raise HTTPException(status_code=404, detail="调班申请不存在")
        if req.status not in ("CALCULATED", "NO_SOLUTION"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"该申请已被处理（当前状态：{req.status}），防止重复审批",
            )

        if not req.candidate_plans or body.selected_plan_idx >= len(req.candidate_plans):
            raise HTTPException(status_code=400, detail="所选调班方案序号无效")

        chosen = req.candidate_plans[body.selected_plan_idx]
        plan = db.get(SchedulePlan, req.plan_id)
        dept = db.get(Department, current_user.dept_id)
        policy = load_dept_policy(dept)  # type: ignore[arg-type]
        nurses_dto = load_dept_nurses(db, current_user.dept_id)
        nurses_dto_map = {n.nurse_id: n for n in nurses_dto}

        # Verify target slot is still active
        target_slot = db.get(ScheduleSlot, req.target_slot_id)
        if target_slot is None or target_slot.status != "ACTIVE":
            raise HTTPException(status_code=409, detail="目标班次已变更，请刷新列表")

        # Snapshot drift & concurrency secondary validation
        if plan.dept_version_hash != req.snapshot_hash:  # type: ignore[union-attr]
            # Validate whether chosen mutations still satisfy all involved nurses' hard constraints
            current_slots = load_plan_slots_dto(db, plan.id)  # type: ignore[union-attr]
            unavails = load_unavailabilities(db, list(nurses_dto_map.keys()), plan.start_date, plan.end_date)  # type: ignore[union-attr]
            allow_override = (policy.max_consecutive_days + 1) if chosen.get("strategy_level") == "YELLOW_OVERRIDE" else None

            # Simulate mutations in memory
            from app.engine.types import SlotDTO
            sim_slots = list(current_slots)
            for m in chosen["mutations"]:
                m_date = date.fromisoformat(m["shift_date"])
                if m["action"] in ("RELIEVE_TO_REST", "CANCEL_FOR_COMP"):
                    matched = [s for s in sim_slots if s.status == "ACTIVE" and s.nurse_id == m["nurse_id"] and s.shift_date == m_date and s.shift_code == m["shift_code"]]
                    if not matched:
                        raise HTTPException(status_code=409, detail="底层排班已变动（原班次已被调整），请点击“重算最新方案”后再审批")
                    matched[0].status = "CANCELLED"
                elif m["action"] in ("ASSIGN_COVER", "ASSIGN_MAKEUP"):
                    sim_slots.append(SlotDTO(m["nurse_id"], m_date, m["shift_code"], status="ACTIVE"))

            for nid in chosen.get("involved_nurse_ids", []):
                if nid in nurses_dto_map:
                    n_s = [s for s in sim_slots if s.nurse_id == nid and s.status == "ACTIVE"]
                    errs = check_nurse_window_constraints(nurses_dto_map[nid], n_s, policy, unavails, allow_consecutive_override=allow_override)
                    if errs:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=f"并发冲突：底层排班已被其他审批更新，执行此方案将导致冲突（{errs[0]}）。请点击“重算最新方案”。",
                        )

        # Apply mutations atomically inside DB transaction
        for m in chosen["mutations"]:
            m_date = date.fromisoformat(m["shift_date"])
            action = m["action"]
            if action in ("RELIEVE_TO_REST", "CANCEL_FOR_COMP"):
                slot_row = db.scalar(
                    select(ScheduleSlot).where(
                        ScheduleSlot.plan_id == plan.id,  # type: ignore[union-attr]
                        ScheduleSlot.nurse_id == m["nurse_id"],
                        ScheduleSlot.shift_date == m_date,
                        ScheduleSlot.shift_code == m["shift_code"],
                        ScheduleSlot.status == "ACTIVE",
                    )
                )
                if slot_row is None:
                    raise HTTPException(status_code=409, detail="并发冲突：目标班次已被变更，请重算方案")
                slot_row.status = "REST_APPROVED" if action == "RELIEVE_TO_REST" else "CANCELLED"
                slot_row.related_swap_id = req.id
                slot_row.version += 1
            elif action in ("ASSIGN_COVER", "ASSIGN_MAKEUP"):
                # Hard double-booking guard inside transaction
                dup = db.scalar(
                    select(ScheduleSlot).where(
                        ScheduleSlot.plan_id == plan.id,  # type: ignore[union-attr]
                        ScheduleSlot.nurse_id == m["nurse_id"],
                        ScheduleSlot.shift_date == m_date,
                        ScheduleSlot.status == "ACTIVE",
                    )
                )
                if dup is not None:
                    raise HTTPException(status_code=409, detail=f"并发防重拦截：护士 {m['nurse_name']} 在 {m_date} 已有班次，请重算方案")
                db.add(
                    ScheduleSlot(
                        plan_id=plan.id,  # type: ignore[union-attr]
                        dept_id=current_user.dept_id,
                        nurse_id=m["nurse_id"],
                        shift_date=m_date,
                        shift_code=m["shift_code"],
                        status="ACTIVE",
                        is_locked=True,
                        source_type="URGENT_COVER" if action == "ASSIGN_COVER" else "MAKEUP_SHIFT",
                        related_swap_id=req.id,
                    )
                )

        # Write double-entry work ledger
        for le in chosen.get("ledger_effects", []):
            db.add(
                NurseWorkLedger(
                    dept_id=current_user.dept_id,
                    nurse_id=le["nurse_id"],
                    change_hours=float(le["change_hours"]),
                    entry_type=le["entry_type"],
                    related_swap_id=req.id,
                    remark=le.get("remark"),
                )
            )

        # Increment cover nurse's recent_urgent_cover_cnt (for anti-burnout fairness)
        cover_id = chosen.get("cover_nurse_id")
        if cover_id:
            cover_prof = db.get(NurseProfile, cover_id)
            if cover_prof:
                cover_prof.recent_urgent_cover_cnt += 1

        req.status = "APPROVED"
        req.selected_plan_idx = body.selected_plan_idx
        req.reviewer_id = current_user.id
        req.review_comment = body.review_comment
        req.reviewed_at = utcnow()
        req.version += 1

        db.flush()
        refresh_plan_snapshot_hash(db, plan)  # type: ignore[arg-type]

        # Outbox notifications to Applicant & Cover Nurse (in same DB transaction)
        makeup_hint = (
            f"系统已为您智能调班至 {chosen['makeup_date']} {SHIFT_CN.get(chosen['makeup_shift'], '')} 补班"
            if chosen.get("makeup_date")
            else "已记入待补班账本(-8h)，后续由系统自动平账"
        )
        enqueue_notification(
            db=db,
            recipient_id=req.applicant_id,
            event_type="SWAP_APPROVED",
            title=f"请假已获护士长批准：{target_slot.shift_date} {SHIFT_CN.get(target_slot.shift_code, '')} 转为休息",
            payload={
                "swap_request_id": req.id,
                "message": f"护士长已同意您的休息申请。{makeup_hint}。",
                "makeup_date": chosen.get("makeup_date"),
                "makeup_shift": chosen.get("makeup_shift"),
            },
        )
        if cover_id:
            comp_hint = (
                f"系统已为您同步调休原 {chosen['makeup_date']} {SHIFT_CN.get(chosen['makeup_shift'], '')}，总工时不变"
                if chosen.get("makeup_date")
                else "已为您记入 +8h 应急顶班调休贡献，优先安排调休"
            )
            enqueue_notification(
                db=db,
                recipient_id=cover_id,
                event_type="COVER_ASSIGNED",
                title=f"应急顶班互助通知：{target_slot.shift_date} {SHIFT_CN.get(target_slot.shift_code, '')}",
                payload={
                    "swap_request_id": req.id,
                    "shift_date": target_slot.shift_date.isoformat(),
                    "shift_code": target_slot.shift_code,
                    "message": f"请您支援 {target_slot.shift_date} {SHIFT_CN.get(target_slot.shift_code, '')}。{comp_hint}。请点击“确认已知晓”。",
                },
            )

        # Refresh post-swap audit report
        templates = load_shift_templates(db, current_user.dept_id)
        updated_slots = load_plan_slots_dto(db, plan.id)  # type: ignore[union-attr]
        unavails = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], plan.start_date, plan.end_date)  # type: ignore[union-attr]
        post_audit = audit_schedule(load_dept_nurses(db, current_user.dept_id), updated_slots, plan.start_date, plan.end_date, policy=policy, templates=templates, unavailabilities=unavails)  # type: ignore[union-attr]
        save_audit_report(db, plan, post_audit, triggered_by=current_user.id)  # type: ignore[arg-type]

        db.add(ScheduleAuditLog(dept_id=current_user.dept_id, actor_id=current_user.id, action="APPROVE_SWAP", target_type="swap_request", target_id=req.id, detail={"strategy": chosen["strategy_level"], "cover_nurse_id": cover_id}))
        db.commit()

        return {
            "ok": True,
            "swap_id": req.id,
            "status": req.status,
            "applied_plan": chosen,
            "post_audit_score": post_audit.humanity_score,
            "post_audit_valid": post_audit.is_valid,
        }


@router.post("/swap-requests/{swap_id}/reject")
def reject_swap_request(
    swap_id: int,
    body: SwapRejectRequest,
    current_user: User = Depends(require_roles("HEAD_NURSE")),
    db: Session = Depends(get_db),
) -> dict:
    with dept_lock_manager.acquire(current_user.dept_id):
        req = db.get(SwapRequest, swap_id)
        if req is None or req.dept_id != current_user.dept_id:
            raise HTTPException(status_code=404, detail="申请不存在")
        if req.status not in ("PENDING", "CALCULATED", "NO_SOLUTION"):
            raise HTTPException(status_code=409, detail="该申请已被处理")
        req.status = "REJECTED"
        req.reviewer_id = current_user.id
        req.review_comment = body.review_comment
        req.reviewed_at = utcnow()
        req.version += 1
        enqueue_notification(
            db=db,
            recipient_id=req.applicant_id,
            event_type="SWAP_REJECTED",
            title="您的临时调班申请未获批准",
            payload={"swap_request_id": req.id, "reason": body.review_comment},
        )
        db.commit()
        return {"ok": True, "status": req.status}


@router.post("/swap-requests/{swap_id}/escalate-voice")
def trigger_swap_voice_escalation(
    swap_id: int,
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> dict:
    """Trigger automated phone voice-call escalation (privacy-masked, no reason spoken)."""
    req = db.get(SwapRequest, swap_id)
    if req is None or req.dept_id != current_user.dept_id:
        raise HTTPException(status_code=404, detail="请假申请不存在")
    slot = db.get(ScheduleSlot, req.target_slot_id)
    applicant = db.get(User, req.applicant_id)
    if slot is None or applicant is None:
        raise HTTPException(status_code=404, detail="关联班次或申请人不存在")

    head_nurses = db.scalars(
        select(User).where(User.dept_id == current_user.dept_id, User.role == "HEAD_NURSE", User.is_active == True)  # noqa: E712
    ).all()
    records = []
    for hn in head_nurses:
        rec = trigger_voice_call_escalation(
            db=db,
            head_nurse_id=hn.id,
            head_nurse_phone=hn.phone,
            swap_request_id=req.id,
            applicant_name=applicant.full_name,
            shift_date=slot.shift_date,
            shift_code=slot.shift_code,
            urgency_level=req.urgency_level,
        )
        records.append({"id": rec.id, "phone": hn.phone, "tts_script": rec.payload.get("tts_script")})
    db.commit()
    return {"ok": True, "escalated_calls": records}


@router.get("/dispatch-logs")
def list_multi_channel_dispatch_logs(
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> list[dict]:
    """View multi-channel notification dispatches (WEBSOCKET / SMS / VOICE_CALL) for Head Nurse."""
    dept_user_ids = list(db.scalars(select(User.id).where(User.dept_id == current_user.dept_id)).all())
    users_map = {u.id: u for u in db.scalars(select(User).where(User.dept_id == current_user.dept_id)).all()}
    rows = db.scalars(
        select(OutboxNotification)
        .where(
            OutboxNotification.recipient_id.in_(dept_user_ids),
            OutboxNotification.channel.in_(["WEBSOCKET", "SMS", "VOICE_CALL"]),
        )
        .order_by(OutboxNotification.created_at.desc())
        .limit(40)
    ).all()
    return [
        {
            "id": r.id,
            "recipient_name": users_map[r.recipient_id].full_name if r.recipient_id in users_map else "",
            "recipient_phone": users_map[r.recipient_id].phone if r.recipient_id in users_map else None,
            "channel": r.channel,
            "event_type": r.event_type,
            "title": r.title,
            "payload": r.payload,
            "delivery_status": r.delivery_status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


# ==================== 5. 护理部督导总览与审计日志（管理视角） ====================
@router.get("/governance")
def get_governance_overview(
    current_user: User = Depends(require_roles("HEAD_NURSE", "DIRECTOR")),
    db: Session = Depends(get_db),
) -> dict:
    """Executive / Nursing Director governance dashboard: staffing safety, care compliance, audit trail."""
    dept = db.get(Department, current_user.dept_id)
    policy = load_dept_policy(dept)  # type: ignore[arg-type]
    nurses = load_dept_nurses(db, current_user.dept_id)

    level_dist: dict[str, int] = {"N0": 0, "N1": 0, "N2": 0, "N3": 0, "N4": 0}
    age_dist = {"22-29岁(青年)": 0, "30-44岁(中坚)": 0, "45岁+(高龄保护)": 0}
    for n in nurses:
        level_dist[n.nursing_level] = level_dist.get(n.nursing_level, 0) + 1
        if n.age >= policy.senior_age_threshold:
            age_dist["45岁+(高龄保护)"] += 1
        elif n.age >= 30:
            age_dist["30-44岁(中坚)"] += 1
        else:
            age_dist["22-29岁(青年)"] += 1

    logs = db.scalars(
        select(ScheduleAuditLog)
        .where(ScheduleAuditLog.dept_id == current_user.dept_id)
        .order_by(ScheduleAuditLog.created_at.desc())
        .limit(30)
    ).all()
    users_map = {u.id: u.full_name for u in db.scalars(select(User).where(User.dept_id == current_user.dept_id)).all()}

    return {
        "dept_name": dept.name if dept else "",
        "total_nurses": len(nurses),
        "senior_n2_plus_count": sum(1 for n in nurses if n.is_senior_level),
        "mentor_count": sum(1 for n in nurses if n.can_mentor),
        "float_pool_count": sum(1 for n in nurses if n.is_float_pool),
        "special_care_summary": {
            "pregnant": sum(1 for n in nurses if n.is_pregnant),
            "lactating": sum(1 for n in nurses if n.is_lactating),
            "no_night_shift": sum(1 for n in nurses if n.no_night_shift),
            "recovery": sum(1 for n in nurses if n.is_recovery),
            "senior_age": age_dist["45岁+(高龄保护)"],
        },
        "level_distribution": level_dist,
        "age_distribution": age_dist,
        "audit_logs": [
            {
                "id": lg.id,
                "actor_name": users_map.get(lg.actor_id, f"ID:{lg.actor_id}"),
                "action": lg.action,
                "target_type": lg.target_type,
                "target_id": lg.target_id,
                "detail": lg.detail,
                "created_at": lg.created_at.isoformat() if lg.created_at else None,
            }
            for lg in logs
        ],
    }

