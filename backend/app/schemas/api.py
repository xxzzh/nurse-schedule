from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


# ==================== AUTH ====================
class LoginRequest(BaseModel):
    employee_no: str = Field(..., min_length=2, max_length=32)
    password: str = Field(..., min_length=4, max_length=64)


class UserSafeInfo(BaseModel):
    """Safe user info returned to ALL roles — strictly omits sensitive management ratings/notes."""
    id: int
    employee_no: str
    full_name: str
    phone: str | None
    role: str
    dept_id: int
    dept_name: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserSafeInfo


# ==================== NURSE PORTAL (OWN DATA ONLY) ====================
class MySlotItem(BaseModel):
    slot_id: int
    plan_id: int
    shift_date: date
    shift_code: str
    shift_name: str
    time_window: str
    status: str
    source_type: str
    is_locked: bool


class MySwapRequestCreate(BaseModel):
    target_slot_id: int
    reason: str = Field(..., min_length=2, max_length=300)
    urgency_level: Literal["NORMAL", "URGENT"] = "NORMAL"


class MySwapRequestItem(BaseModel):
    id: int
    target_slot_id: int
    target_date: date
    target_shift_code: str
    target_shift_name: str
    urgency_level: str
    reason: str
    status: str
    review_comment: str | None
    makeup_date: str | None = None
    makeup_shift_name: str | None = None
    created_at: datetime


class MyLedgerResponse(BaseModel):
    balance_hours: float
    total_credit_hours: float
    total_debt_hours: float
    entries: list[dict[str, Any]]


class NotificationItem(BaseModel):
    id: int
    event_type: str
    title: str
    payload: dict[str, Any]
    delivery_status: str
    acked_at: datetime | None
    created_at: datetime


# ==================== HEAD NURSE / MANAGEMENT PORTAL ====================
class NurseProfileManageItem(BaseModel):
    """Full nurse management dossier — ONLY accessible by HEAD_NURSE / DIRECTOR."""
    user_id: int
    employee_no: str
    full_name: str
    phone: str | None
    age: int
    years_of_service: int
    nursing_level: str
    emergency_skill: int
    workload_capacity: int
    communication_skill: int
    capability_score: float
    can_mentor: bool
    is_pregnant: bool
    is_lactating: bool
    no_night_shift: bool
    is_recovery: bool
    recovery_until: date | None
    is_float_pool: bool
    commute_minutes: int
    recent_urgent_cover_cnt: int
    ledger_balance_hours: float
    care_tags: list[str]
    head_nurse_notes: str | None


class NurseProfileUpdate(BaseModel):
    age: int = Field(..., ge=18, le=65)
    years_of_service: int = Field(..., ge=0, le=45)
    nursing_level: Literal["N0", "N1", "N2", "N3", "N4"]
    emergency_skill: int = Field(..., ge=1, le=5)
    workload_capacity: int = Field(..., ge=1, le=5)
    communication_skill: int = Field(..., ge=1, le=5)
    can_mentor: bool
    is_pregnant: bool = False
    is_lactating: bool = False
    no_night_shift: bool = False
    is_recovery: bool = False
    recovery_until: date | None = None
    is_float_pool: bool = False
    commute_minutes: int = Field(30, ge=1, le=180)
    head_nurse_notes: str | None = None


class NurseCreateRequest(BaseModel):
    employee_no: str = Field(..., min_length=2, max_length=32)
    full_name: str = Field(..., min_length=2, max_length=64)
    phone: str | None = None
    password: str = Field("nurse123", min_length=4, max_length=64)
    profile: NurseProfileUpdate


class UnavailabilityCreate(BaseModel):
    target_date: date
    shift_code: Literal["ALL", "D", "E", "N"] = "ALL"
    reason_type: Literal["ANNUAL_LEAVE", "SICK_LEAVE", "FAMILY_EVENT", "TRAINING", "PREFERENCE"] = "ANNUAL_LEAVE"
    is_hard_constraint: bool = True


class DeptPolicyUpdate(BaseModel):
    min_rest_hours: int = Field(16, ge=12, le=24)
    max_consecutive_days: int = Field(2, ge=1, le=4)
    senior_age_threshold: int = Field(45, ge=35, le=60)
    senior_max_night_per_month: int = Field(2, ge=0, le=10)
    urgent_lead_hours: int = Field(2, ge=1, le=12)


class GeneratePlanRequest(BaseModel):
    plan_name: str = Field(..., min_length=2, max_length=100)
    start_date: date
    end_date: date
    max_time_seconds: float = Field(5.0, ge=1.0, le=20.0)


class SlotManualUpdateRequest(BaseModel):
    nurse_id: int | None = None
    shift_code: Literal["D", "E", "N"] | None = None
    is_locked: bool | None = None
    expected_version: int


class SwapApproveRequest(BaseModel):
    selected_plan_idx: int = Field(0, ge=0)
    review_comment: str | None = None


class SwapRejectRequest(BaseModel):
    review_comment: str = Field(..., min_length=1, max_length=300)


class MutualSwapRequest(BaseModel):
    """
    Atomic 2-nurse mutual swap, N-nurse cyclic rotation, OR 2-day whole-block swap!
    - Single/Cyclic mode: pass `slot_ids` (2~5 slots from distinct nurses)
    - Block swap mode: pass `swap_pairs` (e.g. [[slotA1, slotB1], [slotA2, slotB2]] for 2-day block swap)
    """
    slot_ids: list[int] = Field(default_factory=list, max_length=5)
    swap_pairs: list[list[int]] | None = None
    remark: str = Field("护士私下协商一致协议换班", max_length=200)
    dry_run: bool = False
    force: bool = False


class MutualSwapRecommendRequest(BaseModel):
    source_slot_id: int
    max_results: int = Field(6, ge=1, le=12)


