from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.concurrency import compute_snapshot_hash
from app.engine import (
    AuditReportDTO,
    DeptPolicyDTO,
    NurseProfileDTO,
    ShiftTemplateDTO,
    SlotDTO,
    SwapPlanDTO,
    UnavailabilityDTO,
)
from app.engine.types import ShiftCode
from app.models.orm import (
    AuditReportRecord,
    Department,
    NurseProfile,
    NurseUnavailability,
    NurseWorkLedger,
    SchedulePlan,
    ScheduleSlot,
    ShiftTemplate,
    User,
)


def load_dept_policy(dept: Department) -> DeptPolicyDTO:
    p = dept.schedule_policy or {}
    return DeptPolicyDTO(
        min_rest_hours=int(p.get("min_rest_hours", 16)),
        max_consecutive_days=int(p.get("max_consecutive_days", 2)),
        target_work_days=int(p.get("target_work_days", 2)),
        target_rest_days=int(p.get("target_rest_days", 2)),
        senior_age_threshold=int(p.get("senior_age_threshold", 45)),
        senior_max_night_per_month=int(p.get("senior_max_night_per_month", 2)),
        urgent_lead_hours=int(p.get("urgent_lead_hours", 2)),
    )


def load_shift_templates(db: Session, dept_id: int) -> dict[ShiftCode, ShiftTemplateDTO]:
    rows = db.scalars(select(ShiftTemplate).where(ShiftTemplate.dept_id == dept_id)).all()
    return {
        row.shift_code: ShiftTemplateDTO(
            shift_code=row.shift_code,  # type: ignore[arg-type]
            shift_name=row.shift_name,
            start_hour=row.start_hour,
            end_hour=row.end_hour,
            required_count=row.required_count,
            min_senior_count=row.min_senior_count,
            min_total_capability=row.min_total_capability,
            workload_weight=row.workload_weight,
        )
        for row in rows
    }


def load_dept_nurses(db: Session, dept_id: int) -> list[NurseProfileDTO]:
    rows = db.execute(
        select(User, NurseProfile)
        .join(NurseProfile, NurseProfile.user_id == User.id)
        .where(User.dept_id == dept_id, User.role == "NURSE", User.is_active == True)  # noqa: E712
        .order_by(User.employee_no.asc())
    ).all()

    # Aggregate ledger balances
    ledger_rows = db.execute(
        select(NurseWorkLedger.nurse_id, func.coalesce(func.sum(NurseWorkLedger.change_hours), 0.0))
        .where(NurseWorkLedger.dept_id == dept_id)
        .group_by(NurseWorkLedger.nurse_id)
    ).all()
    balance_map = {nid: float(bal) for nid, bal in ledger_rows}

    result: list[NurseProfileDTO] = []
    for user, prof in rows:
        result.append(
            NurseProfileDTO(
                nurse_id=user.id,
                employee_no=user.employee_no,
                full_name=user.full_name,
                age=prof.age,
                years_of_service=prof.years_of_service,
                nursing_level=prof.nursing_level,  # type: ignore[arg-type]
                emergency_skill=prof.emergency_skill,
                workload_capacity=prof.workload_capacity,
                communication_skill=prof.communication_skill,
                can_mentor=prof.can_mentor,
                is_pregnant=prof.is_pregnant,
                is_lactating=prof.is_lactating,
                no_night_shift=prof.no_night_shift,
                is_recovery=prof.is_recovery,
                recovery_until=prof.recovery_until,
                is_float_pool=prof.is_float_pool,
                commute_minutes=prof.commute_minutes,
                recent_urgent_cover_cnt=prof.recent_urgent_cover_cnt,
                ledger_balance_hours=balance_map.get(user.id, 0.0),
            )
        )
    return result


def load_plan_slots_dto(db: Session, plan_id: int) -> list[SlotDTO]:
    rows = db.scalars(
        select(ScheduleSlot)
        .where(ScheduleSlot.plan_id == plan_id, ScheduleSlot.status == "ACTIVE")
        .order_by(ScheduleSlot.shift_date.asc(), ScheduleSlot.nurse_id.asc())
    ).all()
    return [
        SlotDTO(
            nurse_id=r.nurse_id,
            shift_date=r.shift_date,
            shift_code=r.shift_code,  # type: ignore[arg-type]
            slot_id=r.id,
            status=r.status,
            is_locked=r.is_locked,
            source_type=r.source_type,
        )
        for r in rows
    ]


def load_unavailabilities(db: Session, nurse_ids: list[int], start_date: date, end_date: date) -> list[UnavailabilityDTO]:
    if not nurse_ids:
        return []
    rows = db.scalars(
        select(NurseUnavailability).where(
            NurseUnavailability.nurse_id.in_(nurse_ids),
            NurseUnavailability.target_date >= start_date,
            NurseUnavailability.target_date <= end_date,
        )
    ).all()
    return [
        UnavailabilityDTO(
            nurse_id=r.nurse_id,
            target_date=r.target_date,
            shift_code=r.shift_code,
            reason_type=r.reason_type,
            is_hard_constraint=r.is_hard_constraint,
        )
        for r in rows
    ]


def refresh_plan_snapshot_hash(db: Session, plan: SchedulePlan) -> str:
    rows = db.scalars(
        select(ScheduleSlot).where(ScheduleSlot.plan_id == plan.id, ScheduleSlot.status == "ACTIVE")
    ).all()
    h = compute_snapshot_hash((r.nurse_id, r.shift_date.isoformat(), r.shift_code, r.version) for r in rows)
    plan.dept_version_hash = h
    return h


def serialize_audit_report(report: AuditReportDTO) -> dict[str, Any]:
    return {
        "is_valid": report.is_valid,
        "hard_violation_cnt": report.hard_violation_cnt,
        "warning_cnt": report.warning_cnt,
        "humanity_score": report.humanity_score,
        "grade": report.grade,
        "dimension_scores": [asdict(d) for d in report.dimension_scores],
        "violations": [
            {
                **asdict(v),
                "shift_date": v.shift_date.isoformat() if v.shift_date else None,
            }
            for v in report.violations
        ],
        "nurse_wellbeing": [asdict(w) for w in report.nurse_wellbeing],
        "suggestions": list(report.suggestions),
    }


def save_audit_report(
    db: Session,
    plan: SchedulePlan,
    report: AuditReportDTO,
    triggered_by: int | None,
) -> AuditReportRecord:
    data = serialize_audit_report(report)
    rec = AuditReportRecord(
        plan_id=plan.id,
        dept_id=plan.dept_id,
        is_valid=data["is_valid"],
        hard_violation_cnt=data["hard_violation_cnt"],
        warning_cnt=data["warning_cnt"],
        humanity_score=data["humanity_score"],
        grade=data["grade"],
        dimension_scores=data["dimension_scores"],
        violations=data["violations"],
        nurse_wellbeing=data["nurse_wellbeing"],
        suggestions=data["suggestions"],
        triggered_by=triggered_by,
    )
    db.add(rec)
    plan.last_audit_score = report.humanity_score
    plan.last_audit_passed = report.is_valid
    if plan.status == "DRAFT" and report.is_valid:
        plan.status = "AUDITED"
    return rec


def serialize_swap_plan(plan: SwapPlanDTO) -> dict[str, Any]:
    return {
        "plan_index": plan.plan_index,
        "strategy_level": plan.strategy_level,
        "title": plan.title,
        "summary": plan.summary,
        "alert_level": plan.alert_level,
        "cover_nurse_id": plan.cover_nurse_id,
        "cover_nurse_name": plan.cover_nurse_name,
        "makeup_date": plan.makeup_date.isoformat() if plan.makeup_date else None,
        "makeup_shift": plan.makeup_shift,
        "perturbation_count": plan.perturbation_count,
        "fairness_score": plan.fairness_score,
        "involved_nurse_ids": list(plan.involved_nurse_ids),
        "mutations": [
            {
                "action": m.action,
                "nurse_id": m.nurse_id,
                "nurse_name": m.nurse_name,
                "shift_date": m.shift_date.isoformat(),
                "shift_code": m.shift_code,
                "description": m.description,
            }
            for m in plan.mutations
        ],
        "ledger_effects": list(plan.ledger_effects),
        "warnings": list(plan.warnings),
    }
