from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Department(Base):
    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    schedule_policy: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(64), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # NURSE / HEAD_NURSE / DIRECTOR
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    profile: Mapped["NurseProfile | None"] = relationship("NurseProfile", back_populates="user", uselist=False, foreign_keys="NurseProfile.user_id")


class NurseProfile(Base):
    __tablename__ = "nurse_profiles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    age: Mapped[int] = mapped_column(Integer, nullable=False)
    years_of_service: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    nursing_level: Mapped[str] = mapped_column(String(8), nullable=False)  # N0-N4

    emergency_skill: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    workload_capacity: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    communication_skill: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    can_mentor: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    is_pregnant: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_lactating: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    no_night_shift: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_recovery: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    recovery_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_float_pool: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    commute_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)

    recent_urgent_cover_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    head_nurse_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user: Mapped["User"] = relationship("User", back_populates="profile", foreign_keys=[user_id])


class ShiftTemplate(Base):
    __tablename__ = "shift_templates"
    __table_args__ = (UniqueConstraint("dept_id", "shift_code", name="uq_dept_shift_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False)
    shift_code: Mapped[str] = mapped_column(String(8), nullable=False)  # D / E / N
    shift_name: Mapped[str] = mapped_column(String(32), nullable=False)
    start_hour: Mapped[int] = mapped_column(Integer, nullable=False)
    end_hour: Mapped[int] = mapped_column(Integer, nullable=False)
    required_count: Mapped[int] = mapped_column(Integer, nullable=False)
    min_senior_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    min_total_capability: Mapped[float] = mapped_column(Float, default=6.0, nullable=False)
    workload_weight: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)


class NurseUnavailability(Base):
    __tablename__ = "nurse_unavailabilities"
    __table_args__ = (UniqueConstraint("nurse_id", "target_date", "shift_code", name="uq_nurse_unavail"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nurse_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    shift_code: Mapped[str] = mapped_column(String(8), default="ALL", nullable=False)
    reason_type: Mapped[str] = mapped_column(String(24), default="ANNUAL_LEAVE", nullable=False)
    is_hard_constraint: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SchedulePlan(Base):
    __tablename__ = "schedule_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False, index=True)
    plan_name: Mapped[str] = mapped_column(String(100), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", nullable=False)  # DRAFT/AUDITED/PUBLISHED/ARCHIVED
    dept_version_hash: Mapped[str] = mapped_column(String(64), default="init", nullable=False)
    last_audit_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_audit_passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ScheduleSlot(Base):
    __tablename__ = "schedule_slots"
    __table_args__ = (
        Index("idx_slot_plan_date", "plan_id", "shift_date", "status"),
        Index("idx_slot_nurse_date", "nurse_id", "shift_date", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("schedule_plans.id", ondelete="CASCADE"), nullable=False)
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False)
    nurse_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    shift_date: Mapped[date] = mapped_column(Date, nullable=False)
    shift_code: Mapped[str] = mapped_column(String(8), nullable=False)  # D / E / N
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", nullable=False)  # ACTIVE/REST_APPROVED/CANCELLED
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_type: Mapped[str] = mapped_column(String(24), default="AUTO", nullable=False)
    related_swap_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SwapRequest(Base):
    __tablename__ = "swap_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("schedule_plans.id"), nullable=False)
    applicant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    target_slot_id: Mapped[int] = mapped_column(ForeignKey("schedule_slots.id"), nullable=False)
    urgency_level: Mapped[str] = mapped_column(String(16), default="NORMAL", nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False, index=True)
    snapshot_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    candidate_plans: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    selected_plan_idx: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class NurseWorkLedger(Base):
    __tablename__ = "nurse_work_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False)
    nurse_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    change_hours: Mapped[float] = mapped_column(Float, nullable=False)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)
    related_swap_id: Mapped[int | None] = mapped_column(ForeignKey("swap_requests.id"), nullable=True)
    related_slot_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_slots.id"), nullable=True)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditReportRecord(Base):
    __tablename__ = "audit_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("schedule_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    hard_violation_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    warning_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    humanity_score: Mapped[float] = mapped_column(Float, nullable=False)
    grade: Mapped[str] = mapped_column(String(8), nullable=False)
    dimension_scores: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    violations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    nurse_wellbeing: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    suggestions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    triggered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboxNotification(Base):
    __tablename__ = "outbox_notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(24), default="WEBSOCKET", nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    delivery_status: Mapped[str] = mapped_column(String(16), default="SENT", nullable=False)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ScheduleAuditLog(Base):
    __tablename__ = "schedule_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dept_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
