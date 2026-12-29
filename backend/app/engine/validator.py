from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .types import (
    DEFAULT_SHIFT_TEMPLATES,
    DeptPolicyDTO,
    NurseProfileDTO,
    ShiftCode,
    ShiftTemplateDTO,
    SlotDTO,
    UnavailabilityDTO,
)

# Continuous hour offsets within a single calendar day (0..24)
# N: 00:00-08:00, D: 08:00-16:00, E: 16:00-24:00
SHIFT_HOURS: dict[ShiftCode, tuple[int, int]] = {
    "N": (0, 8),
    "D": (8, 16),
    "E": (16, 24),
}

# Pairs of (day_d_shift, day_d+1_shift) whose rest interval is < 16 hours
# D (8-16) -> next N (24-32): 8h rest (FORBIDDEN)
# E (16-24) -> next N (24-32): 0h rest (FORBIDDEN)
# E (16-24) -> next D (32-40): 8h rest (FORBIDDEN)
FORBIDDEN_NEXT_DAY_PAIRS: tuple[tuple[ShiftCode, ShiftCode], ...] = (
    ("D", "N"),
    ("E", "N"),
    ("E", "D"),
)


def shift_abs_hours(shift_date: date, shift_code: ShiftCode, origin: date) -> tuple[int, int]:
    """Return absolute (start_hour, end_hour) relative to origin 00:00."""
    day_offset = (shift_date - origin).days * 24
    s_h, e_h = SHIFT_HOURS[shift_code]
    return day_offset + s_h, day_offset + e_h


def rest_hours_between(
    d1: date, s1: ShiftCode, d2: date, s2: ShiftCode
) -> int:
    """Compute exact rest gap in hours between two ordered shifts. Negative if overlapping."""
    origin = min(d1, d2)
    a_start, a_end = shift_abs_hours(d1, s1, origin)
    b_start, b_end = shift_abs_hours(d2, s2, origin)
    if a_start <= b_start:
        return b_start - a_end
    return a_start - b_end


def is_clockwise_transition(prev_shift: ShiftCode, next_shift: ShiftCode) -> bool:
    """Clockwise biological rhythm: D -> D/E, E -> E/N, N -> N/D (after rest)."""
    if prev_shift == next_shift:
        return True
    return (prev_shift, next_shift) in {("D", "E"), ("E", "N"), ("N", "D")}


def check_nurse_window_constraints(
    nurse: NurseProfileDTO,
    nurse_slots: list[SlotDTO],
    policy: DeptPolicyDTO,
    unavailabilities: list[UnavailabilityDTO] | None = None,
    allow_consecutive_override: int | None = None,
) -> list[str]:
    """
    Validate a single nurse's active slots against ALL personal hard constraints:
    - No time overlap / max 1 shift per day
    - Rest gap >= policy.min_rest_hours (default 16h)
    - Consecutive work days <= max_consecutive_days (default 2)
    - Special protection (pregnant / lactating / no_night / recovery)
    - Hard unavailabilities (annual leave / sick leave / etc.)
    Returns list of human-readable violation strings (empty if valid).
    """
    errors: list[str] = []
    active = [s for s in nurse_slots if s.status == "ACTIVE"]
    if not active:
        return errors

    origin = min(s.shift_date for s in active)
    sorted_slots = sorted(active, key=lambda s: shift_abs_hours(s.shift_date, s.shift_code, origin))

    unavail_hard: set[tuple[date, str]] = set()
    if unavailabilities:
        for u in unavailabilities:
            if u.nurse_id == nurse.nurse_id and u.is_hard_constraint:
                unavail_hard.add((u.target_date, u.shift_code))

    # 1. Per-slot checks (protection & unavailability & duplicate day)
    by_date: dict[date, list[SlotDTO]] = defaultdict(list)
    for slot in sorted_slots:
        by_date[slot.shift_date].append(slot)
        if slot.shift_code == "N" and not nurse.can_take_night(slot.shift_date):
            errors.append(f"{nurse.full_name} 在 {slot.shift_date} 触发特殊人群免大夜保护红线")
        if (slot.shift_date, "ALL") in unavail_hard or (slot.shift_date, slot.shift_code) in unavail_hard:
            errors.append(f"{nurse.full_name} 在 {slot.shift_date} 处于已批休假/硬忌避日")

    for d, day_slots in by_date.items():
        if len(day_slots) > 1:
            errors.append(f"{nurse.full_name} 在 {d} 被重复排了 {len(day_slots)} 个班次")

    # 2. Adjacent shift rest interval check (>= 16h)
    for i in range(len(sorted_slots) - 1):
        prev_s = sorted_slots[i]
        next_s = sorted_slots[i + 1]
        gap = rest_hours_between(prev_s.shift_date, prev_s.shift_code, next_s.shift_date, next_s.shift_code)
        if gap < 0:
            errors.append(f"{nurse.full_name} 在 {prev_s.shift_date} 存在班次时间重叠")
        elif gap < policy.min_rest_hours:
            errors.append(
                f"{nurse.full_name} 在 {prev_s.shift_date}({prev_s.shift_code}) -> "
                f"{next_s.shift_date}({next_s.shift_code}) 仅休息 {gap} 小时，低于 {policy.min_rest_hours} 小时红线"
            )

    # 3. Consecutive working days check
    max_consec = allow_consecutive_override if allow_consecutive_override is not None else policy.max_consecutive_days
    work_dates = sorted(by_date.keys())
    run = 1
    for i in range(1, len(work_dates)):
        if (work_dates[i] - work_dates[i - 1]).days == 1:
            run += 1
            if run > max_consec:
                errors.append(
                    f"{nurse.full_name} 截至 {work_dates[i]} 连续上班 {run} 天，超过上限 {max_consec} 天"
                )
        else:
            run = 1

    return errors


def check_shift_composition(
    shift_date: date,
    shift_code: ShiftCode,
    assigned_nurses: list[NurseProfileDTO],
    templates: dict[ShiftCode, ShiftTemplateDTO] | None = None,
) -> list[str]:
    """Check clinical staffing safety for a single (date, shift) team."""
    tpls = templates or DEFAULT_SHIFT_TEMPLATES
    tpl = tpls[shift_code]
    errors: list[str] = []

    if len(assigned_nurses) < tpl.required_count:
        errors.append(
            f"{shift_date} {tpl.shift_name} 在岗仅 {len(assigned_nurses)} 人，低于最低要求 {tpl.required_count} 人"
        )

    senior_cnt = sum(1 for n in assigned_nurses if n.is_senior_level)
    if senior_cnt < tpl.min_senior_count:
        errors.append(
            f"{shift_date} {tpl.shift_name} N2+骨干仅 {senior_cnt} 人，低于最低要求 {tpl.min_senior_count} 人"
        )

    total_cap = round(sum(n.capability_score for n in assigned_nurses), 2)
    if total_cap + 1e-6 < tpl.min_total_capability:
        errors.append(
            f"{shift_date} {tpl.shift_name} 综合能力分 {total_cap:.1f}，低于安全门槛 {tpl.min_total_capability:.1f}"
        )

    trainees = [n for n in assigned_nurses if n.is_trainee]
    mentors = [n for n in assigned_nurses if n.can_mentor and n.is_senior_level]
    if trainees and not mentors:
        names = "、".join(t.full_name for t in trainees)
        errors.append(f"{shift_date} {tpl.shift_name} 规培新人({names})缺少带教老师同班")

    if shift_code == "N" and assigned_nurses and senior_cnt == 0:
        errors.append(f"{shift_date} 大夜班禁止纯新手值守，必须至少 1 名 N2+ 骨干")

    return errors


def build_date_range(start_date: date, end_date: date) -> list[date]:
    days = (end_date - start_date).days + 1
    return [start_date + timedelta(days=i) for i in range(days)]
