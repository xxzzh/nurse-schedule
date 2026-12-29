from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

ShiftCode = Literal["D", "E", "N"]
NursingLevel = Literal["N0", "N1", "N2", "N3", "N4"]

SHIFT_ORDER: tuple[ShiftCode, ...] = ("N", "D", "E")
LEVEL_RANK: dict[str, int] = {"N0": 0, "N1": 1, "N2": 2, "N3": 3, "N4": 4}


@dataclass(frozen=True)
class DeptPolicyDTO:
    min_rest_hours: int = 16
    max_consecutive_days: int = 2
    target_work_days: int = 2
    target_rest_days: int = 2
    senior_age_threshold: int = 45
    senior_max_night_per_month: int = 2
    urgent_lead_hours: int = 2


@dataclass(frozen=True)
class ShiftTemplateDTO:
    shift_code: ShiftCode
    shift_name: str
    start_hour: int  # N=0, D=8, E=16
    end_hour: int    # N=8, D=16, E=24
    required_count: int
    min_senior_count: int = 1
    min_total_capability: float = 6.0
    workload_weight: float = 1.0


DEFAULT_SHIFT_TEMPLATES: dict[ShiftCode, ShiftTemplateDTO] = {
    "D": ShiftTemplateDTO("D", "白班", 8, 16, required_count=3, min_senior_count=1, min_total_capability=9.0, workload_weight=1.3),
    "E": ShiftTemplateDTO("E", "小夜班", 16, 24, required_count=2, min_senior_count=1, min_total_capability=6.0, workload_weight=1.1),
    "N": ShiftTemplateDTO("N", "大夜班", 0, 8, required_count=2, min_senior_count=1, min_total_capability=6.2, workload_weight=1.5),
}


@dataclass(frozen=True)
class NurseProfileDTO:
    nurse_id: int
    employee_no: str
    full_name: str
    age: int
    years_of_service: int
    nursing_level: NursingLevel
    emergency_skill: int = 3       # 1-5
    workload_capacity: int = 3     # 1-5
    communication_skill: int = 3   # 1-5
    can_mentor: bool = False
    is_pregnant: bool = False
    is_lactating: bool = False
    no_night_shift: bool = False
    is_recovery: bool = False
    recovery_until: date | None = None
    is_float_pool: bool = False
    commute_minutes: int = 30
    recent_urgent_cover_cnt: int = 0
    ledger_balance_hours: float = 0.0  # <0 means owes makeup shifts, >0 means earned cover credit

    @property
    def is_senior_level(self) -> bool:
        return LEVEL_RANK.get(self.nursing_level, 0) >= 2

    @property
    def is_trainee(self) -> bool:
        return self.nursing_level == "N0"

    @property
    def capability_score(self) -> float:
        """Weighted comprehensive clinical capability score (range ~1.0 to 5.0)."""
        level_bonus = LEVEL_RANK.get(self.nursing_level, 1) * 0.25
        raw = (
            self.emergency_skill * 0.40
            + self.workload_capacity * 0.35
            + self.communication_skill * 0.25
            + level_bonus
        )
        return round(min(5.0, raw), 2)

    def can_take_night(self, target_date: date | None = None) -> bool:
        if self.is_pregnant or self.is_lactating or self.no_night_shift:
            return False
        if self.is_recovery and (self.recovery_until is None or target_date is None or target_date <= self.recovery_until):
            return False
        return True

    def is_in_recovery(self, target_date: date | None = None) -> bool:
        if not self.is_recovery:
            return False
        if self.recovery_until is None or target_date is None:
            return True
        return target_date <= self.recovery_until

    def care_tags(self, policy: DeptPolicyDTO) -> list[str]:
        tags: list[str] = []
        if self.is_pregnant:
            tags.append("孕期保护")
        if self.is_lactating:
            tags.append("哺乳期")
        if self.no_night_shift:
            tags.append("免大夜")
        if self.is_recovery:
            tags.append("康复低负荷")
        if self.age >= policy.senior_age_threshold:
            tags.append(f"高龄关怀({self.age}岁)")
        if self.is_float_pool:
            tags.append("机动备班")
        if self.can_mentor:
            tags.append("带教老师")
        return tags


@dataclass(frozen=True)
class UnavailabilityDTO:
    nurse_id: int
    target_date: date
    shift_code: str = "ALL"  # ALL / D / E / N
    reason_type: str = "ANNUAL_LEAVE"
    is_hard_constraint: bool = True


@dataclass
class SlotDTO:
    nurse_id: int
    shift_date: date
    shift_code: ShiftCode
    slot_id: int | None = None
    status: str = "ACTIVE"
    is_locked: bool = False
    source_type: str = "AUTO"


@dataclass
class AuditViolationDTO:
    code: str
    severity: Literal["ERROR", "WARNING", "INFO"]
    category: str
    message: str
    shift_date: date | None = None
    shift_code: str | None = None
    nurse_id: int | None = None
    nurse_name: str | None = None


@dataclass
class AuditDimensionScore:
    key: str
    label: str
    score: float
    max_score: float
    detail: str


@dataclass
class NurseWellbeingDTO:
    nurse_id: int
    nurse_name: str
    age: int
    nursing_level: str
    care_tags: list[str]
    total_shifts: int
    total_hours: int
    day_shifts: int
    evening_shifts: int
    night_shifts: int
    weekend_shifts: int
    max_consecutive_days: int
    fragmented_work_days: int
    fragmented_rest_days: int
    min_rest_hours: int | None
    fatigue_index: float  # 0-100
    fatigue_level: Literal["GREEN", "YELLOW", "RED"]
    humanity_comment: str


@dataclass
class AuditReportDTO:
    is_valid: bool
    hard_violation_cnt: int
    warning_cnt: int
    humanity_score: float
    grade: Literal["S", "A", "B", "C", "FAIL"]
    dimension_scores: list[AuditDimensionScore] = field(default_factory=list)
    violations: list[AuditViolationDTO] = field(default_factory=list)
    nurse_wellbeing: list[NurseWellbeingDTO] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)


@dataclass
class SwapMutationDTO:
    action: Literal["RELIEVE_TO_REST", "ASSIGN_COVER", "CANCEL_FOR_COMP", "ASSIGN_MAKEUP"]
    nurse_id: int
    nurse_name: str
    shift_date: date
    shift_code: ShiftCode
    description: str


@dataclass
class SwapPlanDTO:
    plan_index: int
    strategy_level: Literal["L1_DIRECT_SWAP", "L2_CHAIN_REPAIR", "L3_FLOAT_LEDGER", "YELLOW_OVERRIDE", "RED_ALERT"]
    title: str
    summary: str
    alert_level: Literal["GREEN", "YELLOW", "RED"]
    cover_nurse_id: int | None
    cover_nurse_name: str | None
    makeup_date: date | None
    makeup_shift: ShiftCode | None
    perturbation_count: int
    fairness_score: float
    involved_nurse_ids: list[int]
    mutations: list[SwapMutationDTO]
    ledger_effects: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
