from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from ortools.sat.python import cp_model

from .types import (
    DEFAULT_SHIFT_TEMPLATES,
    DeptPolicyDTO,
    NurseProfileDTO,
    SHIFT_ORDER,
    ShiftCode,
    ShiftTemplateDTO,
    SlotDTO,
    UnavailabilityDTO,
)
from .validator import FORBIDDEN_NEXT_DAY_PAIRS, build_date_range


@dataclass
class ScheduleResult:
    status: str  # OPTIMAL / FEASIBLE / INFEASIBLE / MODEL_INVALID
    slots: list[SlotDTO]
    solve_time_ms: int
    objective_value: float | None = None
    message: str = ""


def generate_schedule(
    nurses: list[NurseProfileDTO],
    start_date: date,
    end_date: date,
    policy: DeptPolicyDTO | None = None,
    templates: dict[ShiftCode, ShiftTemplateDTO] | None = None,
    unavailabilities: list[UnavailabilityDTO] | None = None,
    locked_slots: list[SlotDTO] | None = None,
    prev_boundary_slots: list[SlotDTO] | None = None,
    max_time_seconds: float = 5.0,
) -> ScheduleResult:
    """
    Generate an optimal / high-humanity 3-shift 2-on-2-off nurse schedule using Google OR-Tools CP-SAT.
    Respects clinical hard constraints (headcount, 16h rest, max consecutive days, seniority/capability,
    mentor pairing, pregnant/lactating/no-night protection, and cross-period boundary history from
    previous cycle's last 2 days) and optimizes humanity soft objectives.
    """
    policy = policy or DeptPolicyDTO()
    templates = templates or DEFAULT_SHIFT_TEMPLATES
    unavailabilities = unavailabilities or []
    locked_slots = locked_slots or []
    prev_boundary_slots = prev_boundary_slots or []

    dates = build_date_range(start_date, end_date)
    num_days = len(dates)
    num_nurses = len(nurses)
    if num_days <= 0 or num_nurses == 0:
        return ScheduleResult(status="INFEASIBLE", slots=[], solve_time_ms=0, message="无有效日期或护士名单")

    date_to_idx = {d: i for i, d in enumerate(dates)}
    nurse_id_to_idx = {n.nurse_id: i for i, n in enumerate(nurses)}

    model = cp_model.CpModel()

    # 1. Decision variables: x[n, d, s] in {0, 1}
    x: dict[tuple[int, int, ShiftCode], cp_model.IntVar] = {}
    work: dict[tuple[int, int], cp_model.IntVar] = {}
    for ni in range(num_nurses):
        for di in range(num_days):
            work[ni, di] = model.NewBoolVar(f"w_{ni}_{di}")
            for s in SHIFT_ORDER:
                x[ni, di, s] = model.NewBoolVar(f"x_{ni}_{di}_{s}")
            # Max 1 shift per day; work[ni, di] == sum of shifts on day di
            model.Add(sum(x[ni, di, s] for s in SHIFT_ORDER) == work[ni, di])

    # Pre-index unavailabilities
    hard_unavail: set[tuple[int, int, str]] = set()
    soft_unavail: list[tuple[int, int, str]] = []
    for u in unavailabilities:
        if u.nurse_id in nurse_id_to_idx and u.target_date in date_to_idx:
            ni = nurse_id_to_idx[u.nurse_id]
            di = date_to_idx[u.target_date]
            if u.is_hard_constraint:
                hard_unavail.add((ni, di, u.shift_code))
            else:
                soft_unavail.append((ni, di, u.shift_code))

    # 2. HARD CONSTRAINTS
    # 2.1 Daily shift staffing, seniority, capability floor, mentor pairing
    senior_indices = [i for i, n in enumerate(nurses) if n.is_senior_level]
    mentor_indices = [i for i, n in enumerate(nurses) if n.can_mentor and n.is_senior_level]
    trainee_indices = [i for i, n in enumerate(nurses) if n.is_trainee]
    cap_scaled = [int(round(n.capability_score * 10)) for n in nurses]

    for di in range(num_days):
        for s in SHIFT_ORDER:
            tpl = templates[s]
            # Exact headcount
            model.Add(sum(x[ni, di, s] for ni in range(num_nurses)) == tpl.required_count)
            # Seniority floor (N2+)
            if tpl.min_senior_count > 0:
                model.Add(sum(x[ni, di, s] for ni in senior_indices) >= tpl.min_senior_count)
            # Capability floor
            min_cap_int = int(round(tpl.min_total_capability * 10))
            if min_cap_int > 0:
                model.Add(sum(cap_scaled[ni] * x[ni, di, s] for ni in range(num_nurses)) >= min_cap_int)
            # Trainee (N0) must work alongside a qualified mentor
            if trainee_indices:
                if mentor_indices:
                    mentor_sum = sum(x[mi, di, s] for mi in mentor_indices)
                    for ti in trainee_indices:
                        model.Add(x[ti, di, s] <= mentor_sum)
                else:
                    for ti in trainee_indices:
                        model.Add(x[ti, di, s] == 0)

    # 2.2 Personal physiological & protection constraints
    for ni, nurse in enumerate(nurses):
        for di, cur_date in enumerate(dates):
            # Pregnant / lactating / no_night / recovery cannot take N shift
            if not nurse.can_take_night(cur_date):
                model.Add(x[ni, di, "N"] == 0)

            # Hard unavailabilities
            if (ni, di, "ALL") in hard_unavail:
                model.Add(work[ni, di] == 0)
            else:
                for s in SHIFT_ORDER:
                    if (ni, di, s) in hard_unavail:
                        model.Add(x[ni, di, s] == 0)

            # Prevent forbidden next-day transitions (< 16h rest)
            if di < num_days - 1:
                for s1, s2 in FORBIDDEN_NEXT_DAY_PAIRS:
                    model.Add(x[ni, di, s1] + x[ni, di + 1, s2] <= 1)

        # Max consecutive work days (default 2, preventing 3+ days in a row)
        max_consec = policy.max_consecutive_days
        for di in range(num_days - max_consec):
            model.Add(sum(work[ni, di + k] for k in range(max_consec + 1)) <= max_consec)

    # 2.3 Locked slots (preserved strictly)
    for slot in locked_slots:
        if slot.status == "ACTIVE" and slot.is_locked:
            if slot.nurse_id in nurse_id_to_idx and slot.shift_date in date_to_idx:
                ni = nurse_id_to_idx[slot.nurse_id]
                di = date_to_idx[slot.shift_date]
                model.Add(x[ni, di, slot.shift_code] == 1)

    # 2.4 Cross-period boundary guard (prevent end-of-previous-month swaps from causing
    # reverse shifts or 3+ consecutive days on Day 0 / Day 1 of the new cycle)
    if prev_boundary_slots and num_days >= 1:
        from datetime import timedelta
        day_minus_1 = start_date - timedelta(days=1)
        day_minus_2 = start_date - timedelta(days=2)
        prev_by_nurse: dict[int, dict[date, ShiftCode]] = {}
        for ps in prev_boundary_slots:
            if ps.status == "ACTIVE" and ps.nurse_id in nurse_id_to_idx:
                prev_by_nurse.setdefault(nurse_id_to_idx[ps.nurse_id], {})[ps.shift_date] = ps.shift_code

        for ni, pmap in prev_by_nurse.items():
            s_m1 = pmap.get(day_minus_1)
            s_m2 = pmap.get(day_minus_2)
            # Enforce >=16h rest across boundary (day -1 -> day 0)
            if s_m1 is not None:
                for s1, s2 in FORBIDDEN_NEXT_DAY_PAIRS:
                    if s_m1 == s1:
                        model.Add(x[ni, 0, s2] == 0)
            # Enforce max_consecutive_days across boundary
            if policy.max_consecutive_days == 2:
                if s_m2 is not None and s_m1 is not None:
                    model.Add(work[ni, 0] == 0)  # Already worked day -2 and day -1
                elif s_m1 is not None and num_days >= 2:
                    model.Add(work[ni, 0] + work[ni, 1] <= 1)  # Worked day -1 -> can't work both day 0 & day 1

    # 3. SOFT OBJECTIVES (Humanity & Fairness Optimization)
    penalties: list[cp_model.LinearExpr] = []

    # 3.1 Rhythm quality: strongly discourage fragmented work (0-1-0) and fragmented rest (1-0-1)
    # Using LP-tight linear lower-bound inequalities (10x faster convergence in CP-SAT than reified bools)
    for ni in range(num_nurses):
        for di in range(1, num_days - 1):
            # Fragmented single work day: 0 - 1 - 0
            frag_work = model.NewBoolVar(f"fw_{ni}_{di}")
            model.Add(frag_work >= work[ni, di] - work[ni, di - 1] - work[ni, di + 1])
            penalties.append(frag_work * 70)

            # Fragmented single rest day: 1 - 0 - 1 (breaks 2-day rest quality!)
            frag_rest = model.NewBoolVar(f"fr_{ni}_{di}")
            model.Add(frag_rest >= work[ni, di - 1] + work[ni, di + 1] - work[ni, di] - 1)
            penalties.append(frag_rest * 120)

        # Encourage identical shift type during consecutive 2-day work blocks (DD / EE / NN)
        for di in range(num_days - 1):
            for s1 in SHIFT_ORDER:
                for s2 in SHIFT_ORDER:
                    if s1 == s2 or (s1, s2) in FORBIDDEN_NEXT_DAY_PAIRS:
                        continue
                    diff_pair = model.NewBoolVar(f"dp_{ni}_{di}_{s1}_{s2}")
                    model.Add(diff_pair >= x[ni, di, s1] + x[ni, di + 1, s2] - 1)
                    # D->E is clockwise (mild penalty); N->D or N->E consecutive without rest day is harsher
                    weight = 30 if (s1 == "D" and s2 == "E") else 80
                    penalties.append(diff_pair * weight)

        # Discourage quick counter-clockwise flip E -> rest -> D
        for di in range(num_days - 2):
            rev_ed = model.NewBoolVar(f"reved_{ni}_{di}")
            model.Add(rev_ed >= x[ni, di, "E"] + x[ni, di + 2, "D"] - work[ni, di + 1] - 1)
            penalties.append(rev_ed * 45)

    # 3.2 Workload fairness (total shifts), night-shift fairness, weekend fairness
    total_work_vars: list[cp_model.IntVar] = []
    night_vars: list[cp_model.IntVar] = []
    weekend_vars: list[cp_model.IntVar] = []
    weekend_days = [di for di, d in enumerate(dates) if d.weekday() >= 5]

    for ni, nurse in enumerate(nurses):
        tw = model.NewIntVar(0, num_days, f"tw_{ni}")
        model.Add(tw == sum(work[ni, di] for di in range(num_days)))
        total_work_vars.append(tw)

        nw = model.NewIntVar(0, num_days, f"nw_{ni}")
        model.Add(nw == sum(x[ni, di, "N"] for di in range(num_days)))
        night_vars.append(nw)

        ww = model.NewIntVar(0, len(weekend_days), f"ww_{ni}")
        if weekend_days:
            model.Add(ww == sum(work[ni, di] for di in weekend_days))
        else:
            model.Add(ww == 0)
        weekend_vars.append(ww)

        # Senior age night-shift care (age >= threshold)
        if nurse.age >= policy.senior_age_threshold and nurse.can_take_night():
            senior_cap = max(1, math.ceil(policy.senior_max_night_per_month * num_days / 30.0))
            excess_n = model.NewIntVar(0, num_days, f"sen_ex_{ni}")
            model.Add(excess_n >= nw - senior_cap)
            penalties.append(excess_n * 350)
            penalties.append(nw * 40)  # Gently prefer D/E for senior nurses

        # Trainee N0 gentle preference against big night
        if nurse.is_trainee:
            penalties.append(nw * 80)

        # Pregnant / lactating / recovery care
        if nurse.is_pregnant:
            # Prefer Day over Evening for pregnant nurses
            penalties.append(sum(x[ni, di, "E"] for di in range(num_days)) * 20)
        if nurse.is_in_recovery():
            # Reduce high-intensity D overload and overall shifts slightly
            penalties.append(tw * 25)

        # Anti-burnout: nurses with recent urgent covers get gentle relief on nights
        if nurse.recent_urgent_cover_cnt > 0:
            penalties.append(nw * (15 * min(nurse.recent_urgent_cover_cnt, 4)))

        # Ledger debt nudge: if owes hours (<0), slight bonus to work 1 extra shift to settle debt
        if nurse.ledger_balance_hours <= -8.0:
            penalties.append(-tw * 12)
        elif nurse.ledger_balance_hours >= 8.0:
            penalties.append(tw * 12)

    # Fair spread of total work across core full-duty nurses
    standard_nurses = [
        i for i, n in enumerate(nurses)
        if not n.is_recovery and not n.is_pregnant
    ]
    if len(standard_nurses) >= 2:
        max_tw = model.NewIntVar(0, num_days, "max_tw")
        min_tw = model.NewIntVar(0, num_days, "min_tw")
        for ni in standard_nurses:
            model.Add(max_tw >= total_work_vars[ni])
            model.Add(min_tw <= total_work_vars[ni])
        penalties.append((max_tw - min_tw) * 140)

    # Fair spread of night shifts among regular night-eligible younger nurses
    young_night_nurses = [
        i for i, n in enumerate(nurses)
        if n.can_take_night() and n.age < policy.senior_age_threshold and not n.is_trainee
    ]
    if len(young_night_nurses) >= 2:
        max_nw = model.NewIntVar(0, num_days, "max_nw")
        min_nw = model.NewIntVar(0, num_days, "min_nw")
        for ni in young_night_nurses:
            model.Add(max_nw >= night_vars[ni])
            model.Add(min_nw <= night_vars[ni])
        penalties.append((max_nw - min_nw) * 160)

    # Fair spread of weekend shifts
    if weekend_days and len(standard_nurses) >= 2:
        max_ww = model.NewIntVar(0, len(weekend_days), "max_ww")
        min_ww = model.NewIntVar(0, len(weekend_days), "min_ww")
        for ni in standard_nurses:
            model.Add(max_ww >= weekend_vars[ni])
            model.Add(min_ww <= weekend_vars[ni])
        penalties.append((max_ww - min_ww) * 75)

    # Soft unavailabilities
    for ni, di, sc in soft_unavail:
        if sc == "ALL":
            penalties.append(work[ni, di] * 180)
        elif sc in SHIFT_ORDER:
            penalties.append(x[ni, di, sc] * 180)

    # Balance senior staffing across days (prevent stacking all N3/N4 on one shift)
    for di in range(num_days):
        for s in SHIFT_ORDER:
            tpl = templates[s]
            if tpl.required_count >= 2:
                extra_sen = model.NewIntVar(0, num_nurses, f"ex_sen_{di}_{s}")
                model.Add(extra_sen >= sum(x[ni, di, s] for ni in senior_indices) - (tpl.min_senior_count + 1))
                penalties.append(extra_sen * 22)

    model.Minimize(sum(penalties))

    # 4. Solve
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max_time_seconds
    solver.parameters.num_search_workers = 4
    status_code = solver.Solve(model)
    solve_ms = int(solver.WallTime() * 1000)

    status_map = {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.MODEL_INVALID: "MODEL_INVALID",
        cp_model.UNKNOWN: "UNKNOWN",
    }
    status_str = status_map.get(status_code, "UNKNOWN")

    if status_code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return ScheduleResult(
            status=status_str,
            slots=[],
            solve_time_ms=solve_ms,
            message="在当前硬约束下无可行排班解，请检查科室可用人数、骨干配比或休假冲突。",
        )

    locked_map = {
        (sl.nurse_id, sl.shift_date, sl.shift_code): sl
        for sl in locked_slots
        if sl.status == "ACTIVE" and sl.is_locked
    }

    result_slots: list[SlotDTO] = []
    for di, cur_date in enumerate(dates):
        for s in SHIFT_ORDER:
            for ni, nurse in enumerate(nurses):
                if solver.Value(x[ni, di, s]) == 1:
                    is_lck = (nurse.nurse_id, cur_date, s) in locked_map
                    result_slots.append(
                        SlotDTO(
                            nurse_id=nurse.nurse_id,
                            shift_date=cur_date,
                            shift_code=s,
                            status="ACTIVE",
                            is_locked=is_lck,
                            source_type="MANUAL" if is_lck else "AUTO",
                        )
                    )

    return ScheduleResult(
        status=status_str,
        slots=result_slots,
        solve_time_ms=solve_ms,
        objective_value=solver.ObjectiveValue(),
        message=f"求解完成 ({status_str})，共生成 {len(result_slots)} 条排班记录，耗时 {solve_ms}ms。",
    )
