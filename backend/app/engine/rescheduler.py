from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from ortools.sat.python import cp_model

from .types import (
    DEFAULT_SHIFT_TEMPLATES,
    DeptPolicyDTO,
    NurseProfileDTO,
    SHIFT_ORDER,
    ShiftCode,
    ShiftTemplateDTO,
    SlotDTO,
    SwapMutationDTO,
    SwapPlanDTO,
    UnavailabilityDTO,
)
from .validator import (
    FORBIDDEN_NEXT_DAY_PAIRS,
    build_date_range,
    check_nurse_window_constraints,
    check_shift_composition,
)

SHIFT_CN = {"D": "白班", "E": "小夜班", "N": "大夜班"}


def _clone_slots(slots: list[SlotDTO]) -> list[SlotDTO]:
    return [
        SlotDTO(
            nurse_id=s.nurse_id,
            shift_date=s.shift_date,
            shift_code=s.shift_code,
            slot_id=s.slot_id,
            status=s.status,
            is_locked=s.is_locked,
            source_type=s.source_type,
        )
        for s in slots
    ]


def _score_cover_candidate(
    cover_nurse: NurseProfileDTO,
    target_shift: ShiftCode,
    makeup_shift: ShiftCode | None,
    policy: DeptPolicyDTO,
    urgency_level: str,
) -> float:
    """Higher score = fairer, gentler, more suitable cover candidate (0-100 scale)."""
    score = 100.0
    # Anti-burnout: penalize nurses who recently covered urgently
    score -= cover_nurse.recent_urgent_cover_cnt * 12.0
    # Prefer float pool nurses for emergency coverage
    if cover_nurse.is_float_pool:
        score += 8.0
    # Age care: avoid pulling senior nurses into emergency night shifts
    if cover_nurse.age >= policy.senior_age_threshold:
        score -= 18.0 if target_shift == "N" else 6.0
    # Same shift type makeup bonus (prevents D<->N arbitrage)
    if makeup_shift is not None:
        if makeup_shift == target_shift:
            score += 10.0
        else:
            score -= 8.0
    # Urgent mode: favor shorter commute time
    if urgency_level == "URGENT":
        score -= max(0, (cover_nurse.commute_minutes - 15)) * 0.4
    # Ledger awareness: prefer nurses who owe hours (<0) or neutral
    if cover_nurse.ledger_balance_hours < 0:
        score += 6.0
    elif cover_nurse.ledger_balance_hours > 0:
        score -= min(10.0, cover_nurse.ledger_balance_hours * 0.5)
    return round(max(10.0, min(100.0, score)), 1)


def _find_l1_direct_swaps(
    applicant: NurseProfileDTO,
    target_slot: SlotDTO,
    nurses: list[NurseProfileDTO],
    active_slots: list[SlotDTO],
    plan_end_date: date,
    policy: DeptPolicyDTO,
    templates: dict[ShiftCode, ShiftTemplateDTO],
    unavailabilities: list[UnavailabilityDTO],
    urgency_level: str,
    window_days: int = 14,
) -> list[SwapPlanDTO]:
    """
    Tier L1: Direct 1-to-1 swap.
    Cover nurse B takes applicant A's target_slot; A takes one of B's future unlocked slots
    within the repair window so both nurses keep exact workload balance (0 net hours change).
    """
    nurse_map = {n.nurse_id: n for n in nurses}
    window_end = min(plan_end_date, target_slot.shift_date + timedelta(days=window_days))

    by_nurse: dict[int, list[SlotDTO]] = defaultdict(list)
    by_day_shift: dict[tuple[date, ShiftCode], list[SlotDTO]] = defaultdict(list)
    for sl in active_slots:
        by_nurse[sl.nurse_id].append(sl)
        by_day_shift[(sl.shift_date, sl.shift_code)].append(sl)

    # Team remaining on target_slot after applicant leaves
    remaining_target_team = [
        nurse_map[sl.nurse_id]
        for sl in by_day_shift[(target_slot.shift_date, target_slot.shift_code)]
        if sl.nurse_id != applicant.nurse_id and sl.nurse_id in nurse_map
    ]

    candidates: list[SwapPlanDTO] = []

    for cover in nurses:
        if cover.nurse_id == applicant.nurse_id:
            continue
        # Special protection: never pull pregnant or recovery nurses into emergency cover
        if cover.is_pregnant or cover.is_in_recovery(target_slot.shift_date):
            continue
        if target_slot.shift_code == "N" and not cover.can_take_night(target_slot.shift_date):
            continue

        # Must be resting on target_slot.shift_date
        if any(sl.shift_date == target_slot.shift_date for sl in by_nurse[cover.nurse_id]):
            continue

        # Check target_slot clinical safety after cover steps in
        new_target_team = remaining_target_team + [cover]
        if check_shift_composition(target_slot.shift_date, target_slot.shift_code, new_target_team, templates):
            continue

        # Try each future unlocked slot of cover nurse within repair window as makeup swap
        best_for_cover: SwapPlanDTO | None = None
        future_slots = sorted(
            [
                sl for sl in by_nurse[cover.nurse_id]
                if target_slot.shift_date < sl.shift_date <= window_end and not sl.is_locked
            ],
            key=lambda sl: (0 if sl.shift_code == target_slot.shift_code else 1, sl.shift_date),
        )

        for b_slot in future_slots:
            # Applicant must be eligible for b_slot
            if b_slot.shift_code == "N" and not applicant.can_take_night(b_slot.shift_date):
                continue
            # Check clinical composition on b_slot.shift_date after A replaces B
            rem_b_team = [
                nurse_map[sl.nurse_id]
                for sl in by_day_shift[(b_slot.shift_date, b_slot.shift_code)]
                if sl.nurse_id != cover.nurse_id and sl.nurse_id in nurse_map
            ]
            if check_shift_composition(b_slot.shift_date, b_slot.shift_code, rem_b_team + [applicant], templates):
                continue

            # Simulate mutated personal schedules for A and B and verify full window constraints
            a_new_slots = [
                sl for sl in by_nurse[applicant.nurse_id]
                if not (sl.shift_date == target_slot.shift_date and sl.shift_code == target_slot.shift_code)
            ] + [SlotDTO(applicant.nurse_id, b_slot.shift_date, b_slot.shift_code)]

            b_new_slots = [
                sl for sl in by_nurse[cover.nurse_id]
                if not (sl.shift_date == b_slot.shift_date and sl.shift_code == b_slot.shift_code)
            ] + [SlotDTO(cover.nurse_id, target_slot.shift_date, target_slot.shift_code)]

            if check_nurse_window_constraints(applicant, a_new_slots, policy, unavailabilities):
                continue
            if check_nurse_window_constraints(cover, b_new_slots, policy, unavailabilities):
                continue

            fairness = _score_cover_candidate(cover, target_slot.shift_code, b_slot.shift_code, policy, urgency_level)
            same_type_note = "同班种等价互换" if b_slot.shift_code == target_slot.shift_code else "跨班种合规互换"
            plan = SwapPlanDTO(
                plan_index=0,
                strategy_level="L1_DIRECT_SWAP",
                title=f"L1 精准1对1互换：{cover.full_name} 顶班，{applicant.full_name} {b_slot.shift_date.strftime('%m-%d')} 补班",
                summary=(
                    f"{same_type_note}：由 {cover.full_name}({cover.nursing_level}) 顶替 {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]}；"
                    f"同时将 {cover.full_name} 原 {b_slot.shift_date} {SHIFT_CN[b_slot.shift_code]} 调休，改由 {applicant.full_name} 补上。两人工时完全守恒，其余人 0 扰动。"
                ),
                alert_level="GREEN",
                cover_nurse_id=cover.nurse_id,
                cover_nurse_name=cover.full_name,
                makeup_date=b_slot.shift_date,
                makeup_shift=b_slot.shift_code,
                perturbation_count=2,
                fairness_score=fairness,
                involved_nurse_ids=sorted([applicant.nurse_id, cover.nurse_id]),
                mutations=[
                    SwapMutationDTO(
                        action="RELIEVE_TO_REST",
                        nurse_id=applicant.nurse_id,
                        nurse_name=applicant.full_name,
                        shift_date=target_slot.shift_date,
                        shift_code=target_slot.shift_code,
                        description=f"{applicant.full_name} {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]} 获批休息",
                    ),
                    SwapMutationDTO(
                        action="ASSIGN_COVER",
                        nurse_id=cover.nurse_id,
                        nurse_name=cover.full_name,
                        shift_date=target_slot.shift_date,
                        shift_code=target_slot.shift_code,
                        description=f"{cover.full_name} 顶替 {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]}",
                    ),
                    SwapMutationDTO(
                        action="CANCEL_FOR_COMP",
                        nurse_id=cover.nurse_id,
                        nurse_name=cover.full_name,
                        shift_date=b_slot.shift_date,
                        shift_code=b_slot.shift_code,
                        description=f"{cover.full_name} 原 {b_slot.shift_date} {SHIFT_CN[b_slot.shift_code]} 转为调休",
                    ),
                    SwapMutationDTO(
                        action="ASSIGN_MAKEUP",
                        nurse_id=applicant.nurse_id,
                        nurse_name=applicant.full_name,
                        shift_date=b_slot.shift_date,
                        shift_code=b_slot.shift_code,
                        description=f"{applicant.full_name} 智能补班：{b_slot.shift_date} {SHIFT_CN[b_slot.shift_code]}",
                    ),
                ],
                ledger_effects=[
                    {"nurse_id": applicant.nurse_id, "change_hours": -8.0, "entry_type": "EMERGENCY_LEAVE_DEBT", "remark": f"{target_slot.shift_date}应急请假"},
                    {"nurse_id": applicant.nurse_id, "change_hours": 8.0, "entry_type": "AUTO_MAKEUP_CREDIT", "remark": f"{b_slot.shift_date}互换补班平账"},
                    {"nurse_id": cover.nurse_id, "change_hours": 8.0, "entry_type": "URGENT_COVER_CREDIT", "remark": f"顶替{applicant.full_name} {target_slot.shift_date}班"},
                    {"nurse_id": cover.nurse_id, "change_hours": -8.0, "entry_type": "COMP_OFF_USED", "remark": f"{b_slot.shift_date}自动调休平账"},
                ],
            )
            if best_for_cover is None or plan.fairness_score > best_for_cover.fairness_score:
                best_for_cover = plan
                if b_slot.shift_code == target_slot.shift_code:
                    break  # earliest same-shift swap for this cover nurse is already ideal

        if best_for_cover is not None:
            candidates.append(best_for_cover)

    candidates.sort(key=lambda p: p.fairness_score, reverse=True)
    return candidates


def _find_l2_cpsat_chain_repair(
    applicant: NurseProfileDTO,
    target_slot: SlotDTO,
    nurses: list[NurseProfileDTO],
    active_slots: list[SlotDTO],
    plan_start_date: date,
    plan_end_date: date,
    policy: DeptPolicyDTO,
    templates: dict[ShiftCode, ShiftTemplateDTO],
    unavailabilities: list[UnavailabilityDTO],
    exclude_cover_ids: set[int],
    window_days: int = 10,
) -> SwapPlanDTO | None:
    """
    Tier L2: Minimal-perturbation local CP-SAT repair (finds 3-way chain swaps or smart
    multi-slot adjustments while strictly preserving all hard constraints and applicant's total hours).
    """
    win_start = max(plan_start_date, target_slot.shift_date - timedelta(days=2))
    win_end = min(plan_end_date, target_slot.shift_date + timedelta(days=window_days))
    dates = build_date_range(win_start, win_end)
    num_days = len(dates)
    num_nurses = len(nurses)
    date_to_idx = {d: i for i, d in enumerate(dates)}
    nurse_id_to_idx = {n.nurse_id: i for i, n in enumerate(nurses)}
    if target_slot.shift_date not in date_to_idx or applicant.nurse_id not in nurse_id_to_idx:
        return None

    target_di = date_to_idx[target_slot.shift_date]
    app_ni = nurse_id_to_idx[applicant.nurse_id]

    orig_grid: set[tuple[int, int, ShiftCode]] = set()
    locked_grid: set[tuple[int, int, ShiftCode]] = set()
    for sl in active_slots:
        if sl.nurse_id in nurse_id_to_idx and sl.shift_date in date_to_idx:
            key = (nurse_id_to_idx[sl.nurse_id], date_to_idx[sl.shift_date], sl.shift_code)
            orig_grid.add(key)
            if sl.is_locked:
                locked_grid.add(key)

    model = cp_model.CpModel()
    x: dict[tuple[int, int, ShiftCode], cp_model.IntVar] = {}
    work: dict[tuple[int, int], cp_model.IntVar] = {}
    for ni in range(num_nurses):
        for di in range(num_days):
            work[ni, di] = model.NewBoolVar(f"rw_{ni}_{di}")
            for s in SHIFT_ORDER:
                x[ni, di, s] = model.NewBoolVar(f"rx_{ni}_{di}_{s}")
            model.Add(sum(x[ni, di, s] for s in SHIFT_ORDER) == work[ni, di])

    # Freeze days before target_slot.shift_date and locked cells
    for ni in range(num_nurses):
        for di in range(num_days):
            for s in SHIFT_ORDER:
                orig_val = 1 if (ni, di, s) in orig_grid else 0
                if di < target_di or (ni, di, s) in locked_grid:
                    model.Add(x[ni, di, s] == orig_val)

    # Applicant MUST rest on target_slot.shift_date
    model.Add(work[app_ni, target_di] == 0)

    # Exclude already found L1 covers on target slot so L2 offers a fresh alternative
    for cid in exclude_cover_ids:
        if cid in nurse_id_to_idx:
            model.Add(x[nurse_id_to_idx[cid], target_di, target_slot.shift_code] == 0)

    # Exclude pregnant/recovery from stepping into target_slot
    for ni, nurse in enumerate(nurses):
        if (ni, target_di, target_slot.shift_code) not in orig_grid:
            if nurse.is_pregnant or nurse.is_in_recovery(target_slot.shift_date):
                model.Add(x[ni, target_di, target_slot.shift_code] == 0)

    # Hard staffing, seniority, capability, mentor constraints inside mutable days [target_di..num_days-1]
    senior_indices = [i for i, n in enumerate(nurses) if n.is_senior_level]
    mentor_indices = [i for i, n in enumerate(nurses) if n.can_mentor and n.is_senior_level]
    trainee_indices = [i for i, n in enumerate(nurses) if n.is_trainee]
    cap_scaled = [int(round(n.capability_score * 10)) for n in nurses]

    for di in range(target_di, num_days):
        for s in SHIFT_ORDER:
            tpl = templates[s]
            orig_cnt = sum(1 for ni in range(num_nurses) if (ni, di, s) in orig_grid)
            model.Add(sum(x[ni, di, s] for ni in range(num_nurses)) == max(tpl.required_count, orig_cnt))
            model.Add(sum(x[ni, di, s] for ni in senior_indices) >= tpl.min_senior_count)
            model.Add(sum(cap_scaled[ni] * x[ni, di, s] for ni in range(num_nurses)) >= int(round(tpl.min_total_capability * 10)))
            if trainee_indices and mentor_indices:
                msum = sum(x[mi, di, s] for mi in mentor_indices)
                for ti in trainee_indices:
                    model.Add(x[ti, di, s] <= msum)

    # Personal hard constraints across window
    hard_unavail = {
        (nurse_id_to_idx[u.nurse_id], date_to_idx[u.target_date], u.shift_code)
        for u in unavailabilities
        if u.is_hard_constraint and u.nurse_id in nurse_id_to_idx and u.target_date in date_to_idx
    }
    for ni, nurse in enumerate(nurses):
        for di, cur_d in enumerate(dates):
            if di >= target_di:
                if not nurse.can_take_night(cur_d):
                    model.Add(x[ni, di, "N"] == 0)
                if (ni, di, "ALL") in hard_unavail:
                    model.Add(work[ni, di] == 0)
                else:
                    for s in SHIFT_ORDER:
                        if (ni, di, s) in hard_unavail:
                            model.Add(x[ni, di, s] == 0)
            if di < num_days - 1:
                for s1, s2 in FORBIDDEN_NEXT_DAY_PAIRS:
                    model.Add(x[ni, di, s1] + x[ni, di + 1, s2] <= 1)

        max_c = policy.max_consecutive_days
        for di in range(num_days - max_c):
            model.Add(sum(work[ni, di + k] for k in range(max_c + 1)) <= max_c)

    # Conservation: every nurse keeps the same total shifts within [target_di..num_days-1]
    for ni in range(num_nurses):
        orig_tot = sum(1 for di in range(target_di, num_days) for s in SHIFT_ORDER if (ni, di, s) in orig_grid)
        model.Add(sum(work[ni, di] for di in range(target_di, num_days)) == orig_tot)

    # Objective: minimize total number of changed cells
    diff_terms: list[cp_model.LinearExpr] = []
    for ni in range(num_nurses):
        for di in range(target_di, num_days):
            for s in SHIFT_ORDER:
                orig_val = 1 if (ni, di, s) in orig_grid else 0
                if orig_val == 1:
                    diff_terms.append(1 - x[ni, di, s])
                else:
                    diff_terms.append(x[ni, di, s])
    model.Minimize(sum(diff_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 1.5
    solver.parameters.num_search_workers = 4
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None

    # Extract mutations and verify full-plan window safety
    mutations: list[SwapMutationDTO] = []
    involved: set[int] = {applicant.nurse_id}
    cover_nurse: NurseProfileDTO | None = None
    makeup_date: date | None = None
    makeup_shift: ShiftCode | None = None

    for di in range(target_di, num_days):
        cur_d = dates[di]
        for s in SHIFT_ORDER:
            for ni, nurse in enumerate(nurses):
                orig_val = 1 if (ni, di, s) in orig_grid else 0
                new_val = solver.Value(x[ni, di, s])
                if orig_val == new_val:
                    continue
                involved.add(nurse.nurse_id)
                if orig_val == 1 and new_val == 0:
                    if nurse.nurse_id == applicant.nurse_id and cur_d == target_slot.shift_date:
                        mutations.append(SwapMutationDTO(
                            "RELIEVE_TO_REST", nurse.nurse_id, nurse.full_name, cur_d, s,
                            f"{nurse.full_name} {cur_d} {SHIFT_CN[s]} 获批休息"
                        ))
                    else:
                        mutations.append(SwapMutationDTO(
                            "CANCEL_FOR_COMP", nurse.nurse_id, nurse.full_name, cur_d, s,
                            f"{nurse.full_name} 原 {cur_d} {SHIFT_CN[s]} 调出/调休"
                        ))
                elif orig_val == 0 and new_val == 1:
                    if cur_d == target_slot.shift_date and s == target_slot.shift_code:
                        cover_nurse = nurse
                        mutations.append(SwapMutationDTO(
                            "ASSIGN_COVER", nurse.nurse_id, nurse.full_name, cur_d, s,
                            f"{nurse.full_name} 顶替 {cur_d} {SHIFT_CN[s]}"
                        ))
                    elif nurse.nurse_id == applicant.nurse_id:
                        makeup_date = cur_d
                        makeup_shift = s
                        mutations.append(SwapMutationDTO(
                            "ASSIGN_MAKEUP", nurse.nurse_id, nurse.full_name, cur_d, s,
                            f"{nurse.full_name} 链式补班：{cur_d} {SHIFT_CN[s]}"
                        ))
                    else:
                        mutations.append(SwapMutationDTO(
                            "ASSIGN_COVER", nurse.nurse_id, nurse.full_name, cur_d, s,
                            f"{nurse.full_name} 链式承接 {cur_d} {SHIFT_CN[s]}"
                        ))

    if cover_nurse is None:
        return None

    # Guard against boundary violation with days outside [win_start, win_end]
    mutated_all = _apply_mutations_in_memory(active_slots, mutations)
    nurse_map = {n.nurse_id: n for n in nurses}
    for nid in involved:
        n_slots = [sl for sl in mutated_all if sl.nurse_id == nid and sl.status == "ACTIVE"]
        if check_nurse_window_constraints(nurse_map[nid], n_slots, policy, unavailabilities):
            return None

    fairness = _score_cover_candidate(cover_nurse, target_slot.shift_code, makeup_shift, policy, "NORMAL") - 3.0
    return SwapPlanDTO(
        plan_index=0,
        strategy_level="L2_CHAIN_REPAIR",
        title=f"L2 链式最小扰动：{cover_nurse.full_name} 顶班，涉及 {len(involved)} 人闭环平账",
        summary=(
            f"CP-SAT 局部链式优化：由 {cover_nurse.full_name} 顶替 {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]}，"
            f"共 {len(involved)} 名护士接力置换，{applicant.full_name} 调至 {makeup_date} {SHIFT_CN[makeup_shift] if makeup_shift else ''} 补班，全员工时守恒。"
        ),
        alert_level="GREEN",
        cover_nurse_id=cover_nurse.nurse_id,
        cover_nurse_name=cover_nurse.full_name,
        makeup_date=makeup_date,
        makeup_shift=makeup_shift,
        perturbation_count=len(involved),
        fairness_score=round(max(10.0, fairness), 1),
        involved_nurse_ids=sorted(involved),
        mutations=mutations,
        ledger_effects=[
            {"nurse_id": applicant.nurse_id, "change_hours": -8.0, "entry_type": "EMERGENCY_LEAVE_DEBT", "remark": f"{target_slot.shift_date}应急请假"},
            {"nurse_id": applicant.nurse_id, "change_hours": 8.0, "entry_type": "AUTO_MAKEUP_CREDIT", "remark": f"{makeup_date}链式补班平账"},
        ],
    )


def _find_l3_float_or_ledger_plan(
    applicant: NurseProfileDTO,
    target_slot: SlotDTO,
    nurses: list[NurseProfileDTO],
    active_slots: list[SlotDTO],
    policy: DeptPolicyDTO,
    templates: dict[ShiftCode, ShiftTemplateDTO],
    unavailabilities: list[UnavailabilityDTO],
    urgency_level: str,
    exclude_cover_ids: set[int],
    allow_yellow_override: bool = False,
) -> SwapPlanDTO | None:
    """
    Tier L3: Float pool / resting nurse covers today (+8h credit in ledger), while applicant rests today
    (-8h makeup debt in ledger, automatically settled in future cycle).
    If allow_yellow_override=True, permits a controlled 3-day consecutive exception with explicit warning.
    """
    nurse_map = {n.nurse_id: n for n in nurses}
    by_nurse: dict[int, list[SlotDTO]] = defaultdict(list)
    by_day_shift: dict[tuple[date, ShiftCode], list[SlotDTO]] = defaultdict(list)
    for sl in active_slots:
        by_nurse[sl.nurse_id].append(sl)
        by_day_shift[(sl.shift_date, sl.shift_code)].append(sl)

    rem_team = [
        nurse_map[sl.nurse_id]
        for sl in by_day_shift[(target_slot.shift_date, target_slot.shift_code)]
        if sl.nurse_id != applicant.nurse_id and sl.nurse_id in nurse_map
    ]

    best: tuple[float, NurseProfileDTO] | None = None
    consec_limit = (policy.max_consecutive_days + 1) if allow_yellow_override else None

    for cover in nurses:
        if cover.nurse_id == applicant.nurse_id or cover.nurse_id in exclude_cover_ids:
            continue
        if cover.is_pregnant or cover.is_in_recovery(target_slot.shift_date):
            continue
        if target_slot.shift_code == "N" and not cover.can_take_night(target_slot.shift_date):
            continue
        if any(sl.shift_date == target_slot.shift_date for sl in by_nurse[cover.nurse_id]):
            continue
        if check_shift_composition(target_slot.shift_date, target_slot.shift_code, rem_team + [cover], templates):
            continue

        sim_slots = by_nurse[cover.nurse_id] + [SlotDTO(cover.nurse_id, target_slot.shift_date, target_slot.shift_code)]
        if check_nurse_window_constraints(cover, sim_slots, policy, unavailabilities, allow_consecutive_override=consec_limit):
            continue

        sc = _score_cover_candidate(cover, target_slot.shift_code, None, policy, urgency_level) - (15.0 if allow_yellow_override else 5.0)
        if best is None or sc > best[0]:
            best = (sc, cover)

    if best is None:
        return None

    score, cover = best
    if allow_yellow_override:
        return SwapPlanDTO(
            plan_index=0,
            strategy_level="YELLOW_OVERRIDE",
            title=f"黄灯受控破例：{cover.full_name} 紧急顶班（将连上3天，需特批补偿）",
            summary=(
                f"科室常规硬约束已满载。建议由高抗压骨干 {cover.full_name} 破例紧急顶替 {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]}，"
                f"记入 +8h 应急顶班调休（建议给与加班/双倍调休关怀）；{applicant.full_name} 记入 -8h 待补班账本。"
            ),
            alert_level="YELLOW",
            cover_nurse_id=cover.nurse_id,
            cover_nurse_name=cover.full_name,
            makeup_date=None,
            makeup_shift=None,
            perturbation_count=1,
            fairness_score=round(max(10.0, score), 1),
            involved_nurse_ids=sorted([applicant.nurse_id, cover.nurse_id]),
            mutations=[
                SwapMutationDTO("RELIEVE_TO_REST", applicant.nurse_id, applicant.full_name, target_slot.shift_date, target_slot.shift_code, f"{applicant.full_name} 获批休息（记待补班 -8h）"),
                SwapMutationDTO("ASSIGN_COVER", cover.nurse_id, cover.full_name, target_slot.shift_date, target_slot.shift_code, f"{cover.full_name} 黄灯破例紧急顶班（记调休 +8h）"),
            ],
            ledger_effects=[
                {"nurse_id": applicant.nurse_id, "change_hours": -8.0, "entry_type": "EMERGENCY_LEAVE_DEBT", "remark": f"{target_slot.shift_date}应急请假，待下期自动补班"},
                {"nurse_id": cover.nurse_id, "change_hours": 8.0, "entry_type": "URGENT_COVER_CREDIT", "remark": f"黄灯破例顶替{applicant.full_name}，优先安排调休"},
            ],
            warnings=[f"{cover.full_name} 顶班后将连续工作 {policy.max_consecutive_days + 1} 天，请护士长确认其体能并尽快安排补偿连休。"],
        )

    tag = "机动备班" if cover.is_float_pool else "休息护士应急顶岗"
    return SwapPlanDTO(
        plan_index=0,
        strategy_level="L3_FLOAT_LEDGER",
        title=f"L3 {tag} + 工时账本：{cover.full_name} 顶班，{applicant.full_name} 记待补班",
        summary=(
            f"由 {cover.full_name}({tag}) 顶替 {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]} 并记入 +8h 顶班调休积分；"
            f"{applicant.full_name} 今日安心休息，记入 -8h 待补班账本，由系统在后续空缺或下周期排班中自动抵扣。"
        ),
        alert_level="GREEN",
        cover_nurse_id=cover.nurse_id,
        cover_nurse_name=cover.full_name,
        makeup_date=None,
        makeup_shift=None,
        perturbation_count=1,
        fairness_score=round(max(10.0, score), 1),
        involved_nurse_ids=sorted([applicant.nurse_id, cover.nurse_id]),
        mutations=[
            SwapMutationDTO("RELIEVE_TO_REST", applicant.nurse_id, applicant.full_name, target_slot.shift_date, target_slot.shift_code, f"{applicant.full_name} 获批休息（记待补班 -8h）"),
            SwapMutationDTO("ASSIGN_COVER", cover.nurse_id, cover.full_name, target_slot.shift_date, target_slot.shift_code, f"{cover.full_name} 顶替 {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]}（记 +8h）"),
        ],
        ledger_effects=[
            {"nurse_id": applicant.nurse_id, "change_hours": -8.0, "entry_type": "EMERGENCY_LEAVE_DEBT", "remark": f"{target_slot.shift_date}应急请假，待自动补班"},
            {"nurse_id": cover.nurse_id, "change_hours": 8.0, "entry_type": "URGENT_COVER_CREDIT", "remark": f"顶替{applicant.full_name} {target_slot.shift_date}班"},
        ],
    )


def _apply_mutations_in_memory(active_slots: list[SlotDTO], mutations: list[SwapMutationDTO]) -> list[SlotDTO]:
    res = _clone_slots(active_slots)
    for m in mutations:
        if m.action in ("RELIEVE_TO_REST", "CANCEL_FOR_COMP"):
            for sl in res:
                if sl.status == "ACTIVE" and sl.nurse_id == m.nurse_id and sl.shift_date == m.shift_date and sl.shift_code == m.shift_code:
                    sl.status = "REST_APPROVED" if m.action == "RELIEVE_TO_REST" else "CANCELLED"
                    break
        elif m.action in ("ASSIGN_COVER", "ASSIGN_MAKEUP"):
            res.append(
                SlotDTO(
                    nurse_id=m.nurse_id,
                    shift_date=m.shift_date,
                    shift_code=m.shift_code,
                    status="ACTIVE",
                    source_type="URGENT_COVER" if m.action == "ASSIGN_COVER" else "MAKEUP_SHIFT",
                )
            )
    return res


def compute_emergency_swap_plans(
    applicant: NurseProfileDTO,
    target_slot: SlotDTO,
    nurses: list[NurseProfileDTO],
    all_slots: list[SlotDTO],
    plan_start_date: date,
    plan_end_date: date,
    policy: DeptPolicyDTO | None = None,
    templates: dict[ShiftCode, ShiftTemplateDTO] | None = None,
    unavailabilities: list[UnavailabilityDTO] | None = None,
    urgency_level: str = "NORMAL",
    max_plans: int = 3,
) -> list[SwapPlanDTO]:
    """
    Generate Top-N ranked emergency rescheduling plans using 3-tier escalation:
    L1 (1-to-1 direct swap) -> L2 (CP-SAT chain repair) -> L3 (Float pool + ledger) -> Yellow/Red alert.
    """
    policy = policy or DeptPolicyDTO()
    templates = templates or DEFAULT_SHIFT_TEMPLATES
    unavailabilities = unavailabilities or []
    active_slots = [s for s in all_slots if s.status == "ACTIVE"]

    plans: list[SwapPlanDTO] = []
    used_cover_ids: set[int] = set()

    # 1. L1 Direct 1-to-1 swaps (take top 2 distinct cover nurses)
    l1_candidates = _find_l1_direct_swaps(
        applicant, target_slot, nurses, active_slots, plan_end_date,
        policy, templates, unavailabilities, urgency_level,
    )
    for p in l1_candidates:
        if len(plans) >= 2:
            break
        plans.append(p)
        if p.cover_nurse_id is not None:
            used_cover_ids.add(p.cover_nurse_id)

    # 2. L2 CP-SAT chain repair (offers a fresh alternative if space remains)
    if len(plans) < max_plans:
        l2_plan = _find_l2_cpsat_chain_repair(
            applicant, target_slot, nurses, active_slots, plan_start_date, plan_end_date,
            policy, templates, unavailabilities, used_cover_ids,
        )
        if l2_plan is not None:
            plans.append(l2_plan)
            if l2_plan.cover_nurse_id is not None:
                used_cover_ids.add(l2_plan.cover_nurse_id)

    # 3. L3 Float pool / ledger fallback (always useful as an alternative when nurses prefer not to swap)
    if len(plans) < max_plans:
        l3_plan = _find_l3_float_or_ledger_plan(
            applicant, target_slot, nurses, active_slots, policy, templates,
            unavailabilities, urgency_level, used_cover_ids, allow_yellow_override=False,
        )
        if l3_plan is not None:
            plans.append(l3_plan)
            if l3_plan.cover_nurse_id is not None:
                used_cover_ids.add(l3_plan.cover_nurse_id)

    # 4. If still 0 plans under strict hard rules -> Yellow controlled override
    if not plans:
        yellow = _find_l3_float_or_ledger_plan(
            applicant, target_slot, nurses, active_slots, policy, templates,
            unavailabilities, urgency_level, set(), allow_yellow_override=True,
        )
        if yellow is not None:
            plans.append(yellow)

    # 5. If even yellow fails -> Red alert (request cross-department hospital float pool)
    if not plans:
        plans.append(
            SwapPlanDTO(
                plan_index=0,
                strategy_level="RED_ALERT",
                title="红灯人力告急：科室内部无合法顶班人选，需申请护理部跨科机动支援",
                summary=(
                    f"科室在 {target_slot.shift_date} {SHIFT_CN[target_slot.shift_code]} 已跌破安全人力红线，"
                    "建议立即一键呼叫护理部跨科机动护士库支援，或由上一班在院骨干临时缓冲交接。"
                ),
                alert_level="RED",
                cover_nurse_id=None,
                cover_nurse_name=None,
                makeup_date=None,
                makeup_shift=None,
                perturbation_count=0,
                fairness_score=0.0,
                involved_nurse_ids=[applicant.nurse_id],
                mutations=[
                    SwapMutationDTO(
                        "RELIEVE_TO_REST", applicant.nurse_id, applicant.full_name,
                        target_slot.shift_date, target_slot.shift_code,
                        f"{applicant.full_name} 紧急离岗，待跨科支援补位"
                    )
                ],
                ledger_effects=[
                    {"nurse_id": applicant.nurse_id, "change_hours": -8.0, "entry_type": "EMERGENCY_LEAVE_DEBT", "remark": "红灯紧急请假待补班"}
                ],
                warnings=["请立即联系护理部调配跨科机动护士，严禁空岗。"],
            )
        )

    for idx, p in enumerate(plans):
        p.plan_index = idx
    return plans
