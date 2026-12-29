from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from .types import (
    AuditDimensionScore,
    AuditReportDTO,
    AuditViolationDTO,
    DEFAULT_SHIFT_TEMPLATES,
    DeptPolicyDTO,
    NurseProfileDTO,
    NurseWellbeingDTO,
    SHIFT_ORDER,
    ShiftCode,
    ShiftTemplateDTO,
    SlotDTO,
    UnavailabilityDTO,
)
from .validator import (
    build_date_range,
    check_nurse_window_constraints,
    check_shift_composition,
    is_clockwise_transition,
    rest_hours_between,
    shift_abs_hours,
)


def audit_schedule(
    nurses: list[NurseProfileDTO],
    slots: list[SlotDTO],
    start_date: date,
    end_date: date,
    policy: DeptPolicyDTO | None = None,
    templates: dict[ShiftCode, ShiftTemplateDTO] | None = None,
    unavailabilities: list[UnavailabilityDTO] | None = None,
) -> AuditReportDTO:
    """
    Dual-dimension Schedule Auditor:
    1. Hard Validity Audit (zero tolerance: headcount, overlap, >=16h rest, consecutive days,
       seniority/capability/mentor pairing, pregnant/lactating/no-night & leave red lines).
    2. Six-dimension Humanity & Fairness Audit (0-100 score + S/A/B/C/FAIL grade + per-nurse
       wellbeing diagnosis + actionable optimization suggestions).
    """
    policy = policy or DeptPolicyDTO()
    templates = templates or DEFAULT_SHIFT_TEMPLATES
    unavailabilities = unavailabilities or []

    dates = build_date_range(start_date, end_date)
    num_days = len(dates)
    nurse_map = {n.nurse_id: n for n in nurses}
    active_slots = [s for s in slots if s.status == "ACTIVE" and start_date <= s.shift_date <= end_date]

    violations: list[AuditViolationDTO] = []
    suggestions: list[str] = []

    # Group slots by (date, shift) and by nurse
    by_day_shift: dict[tuple[date, ShiftCode], list[SlotDTO]] = defaultdict(list)
    by_nurse: dict[int, list[SlotDTO]] = defaultdict(list)
    for sl in active_slots:
        by_day_shift[(sl.shift_date, sl.shift_code)].append(sl)
        by_nurse[sl.nurse_id].append(sl)

    # =========================================================================
    # PART 1: HARD VALIDITY AUDIT
    # =========================================================================
    # 1.1 Shift staffing & clinical safety composition
    cap_by_shift_type: dict[ShiftCode, list[float]] = defaultdict(list)
    for d in dates:
        for s in SHIFT_ORDER:
            assigned = [nurse_map[sl.nurse_id] for sl in by_day_shift[(d, s)] if sl.nurse_id in nurse_map]
            cap_by_shift_type[s].append(sum(n.capability_score for n in assigned))
            comp_errors = check_shift_composition(d, s, assigned, templates)
            for err in comp_errors:
                code = "H-01" if "低于最低要求" in err and "骨干" not in err else (
                    "H-06" if "综合能力分" in err else "H-05"
                )
                violations.append(
                    AuditViolationDTO(
                        code=code,
                        severity="ERROR",
                        category="临床有效性",
                        message=err,
                        shift_date=d,
                        shift_code=s,
                    )
                )

    # 1.2 Personal physiological & protection red lines
    for nurse in nurses:
        n_slots = by_nurse.get(nurse.nurse_id, [])
        p_errors = check_nurse_window_constraints(nurse, n_slots, policy, unavailabilities)
        for err in p_errors:
            if "重复排了" in err or "时间重叠" in err:
                code = "H-02"
            elif "低于" in err and "小时红线" in err:
                code = "H-03"
            elif "连续上班" in err:
                code = "H-04"
            else:
                code = "H-07"
            violations.append(
                AuditViolationDTO(
                    code=code,
                    severity="ERROR",
                    category="生理安全与人文红线",
                    message=err,
                    nurse_id=nurse.nurse_id,
                    nurse_name=nurse.full_name,
                )
            )

    hard_violation_cnt = sum(1 for v in violations if v.severity == "ERROR")

    # =========================================================================
    # PART 2: SIX-DIMENSION HUMANITY & FAIRNESS AUDIT (100 POINTS)
    # (Hard clinical safety is NEVER waived; voluntary MUTUAL_SWAP soft rhythm
    #  deviations are transparently waived so accommodating nurses' personal
    #  agreements never unfairly penalizes the Head Nurse's audit grade.)
    # =========================================================================
    total_frag_work = 0
    total_frag_rest = 0
    penalized_frag_work = 0
    penalized_frag_rest = 0
    waived_rhythm_cnt = 0
    anti_clockwise_cnt = 0
    penalized_anti_cw = 0
    senior_night_excess_cnt = 0
    recovery_overload_cnt = 0
    burnout_warning_cnt = 0
    voluntary_swap_nurse_cnt = 0

    nurse_wellbeing_list: list[NurseWellbeingDTO] = []
    std_work_counts: list[int] = []
    young_night_counts: list[int] = []
    std_weekend_counts: list[int] = []

    senior_night_cap = max(1, math.ceil(policy.senior_max_night_per_month * num_days / 30.0))
    avg_shifts_all = (len(active_slots) / len(nurses)) if nurses else 0.0

    for nurse in nurses:
        n_slots = sorted(
            by_nurse.get(nurse.nurse_id, []),
            key=lambda s: shift_abs_hours(s.shift_date, s.shift_code, start_date),
        )
        day_map = {sl.shift_date: sl.shift_code for sl in n_slots}
        work_vec = [1 if d in day_map else 0 for d in dates]

        d_cnt = sum(1 for sl in n_slots if sl.shift_code == "D")
        e_cnt = sum(1 for sl in n_slots if sl.shift_code == "E")
        n_cnt = sum(1 for sl in n_slots if sl.shift_code == "N")
        wknd_cnt = sum(1 for sl in n_slots if sl.shift_date.weekday() >= 5)
        tot_cnt = len(n_slots)

        voluntary_swap_cnt = sum(1 for sl in n_slots if sl.source_type == "MUTUAL_SWAP")
        has_voluntary_swap = voluntary_swap_cnt > 0
        if has_voluntary_swap:
            voluntary_swap_nurse_cnt += 1

        if not nurse.is_recovery and not nurse.is_pregnant:
            std_work_counts.append(tot_cnt)
            # Exclude nurses who voluntarily swapped weekend shifts from triggering unfair spread penalty
            if not has_voluntary_swap:
                std_weekend_counts.append(wknd_cnt)
        if nurse.can_take_night() and nurse.age < policy.senior_age_threshold and not nurse.is_trainee:
            if not has_voluntary_swap:
                young_night_counts.append(n_cnt)

        # Consecutive days & fragmented work/rest
        max_consec = 0
        cur_run = 0
        for w in work_vec:
            if w == 1:
                cur_run += 1
                max_consec = max(max_consec, cur_run)
            else:
                cur_run = 0

        frag_w = 0
        frag_r = 0
        for i in range(1, num_days - 1):
            if work_vec[i - 1] == 0 and work_vec[i] == 1 and work_vec[i + 1] == 0:
                frag_w += 1
            if work_vec[i - 1] == 1 and work_vec[i] == 0 and work_vec[i + 1] == 1:
                frag_r += 1
        total_frag_work += frag_w
        total_frag_rest += frag_r

        # Voluntary swap soft-rhythm waiver: up to 2 frag events per mutual swap slot
        waive_w = min(frag_w, voluntary_swap_cnt * 2) if has_voluntary_swap else 0
        waive_r = min(frag_r, voluntary_swap_cnt * 2) if has_voluntary_swap else 0
        penalized_frag_work += frag_w - waive_w
        penalized_frag_rest += frag_r - waive_r
        waived_rhythm_cnt += waive_w + waive_r

        # Min rest hours & bio-clock transitions
        min_gap: int | None = None
        personal_anti_cw = 0
        for i in range(len(n_slots) - 1):
            prev_s = n_slots[i]
            next_s = n_slots[i + 1]
            gap = rest_hours_between(prev_s.shift_date, prev_s.shift_code, next_s.shift_date, next_s.shift_code)
            min_gap = gap if min_gap is None else min(min_gap, gap)

            day_diff = (next_s.shift_date - prev_s.shift_date).days
            if day_diff == 1 and prev_s.shift_code != next_s.shift_code:
                if not is_clockwise_transition(prev_s.shift_code, next_s.shift_code):
                    personal_anti_cw += 1
            elif day_diff == 2 and prev_s.shift_code == "E" and next_s.shift_code == "D":
                personal_anti_cw += 1
        anti_clockwise_cnt += personal_anti_cw
        waive_cw = min(personal_anti_cw, voluntary_swap_cnt) if has_voluntary_swap else 0
        penalized_anti_cw += personal_anti_cw - waive_cw
        waived_rhythm_cnt += waive_cw

        # Age & special care checks
        comments: list[str] = []
        if nurse.age >= policy.senior_age_threshold and n_cnt > senior_night_cap:
            excess = n_cnt - senior_night_cap
            senior_night_excess_cnt += excess
            msg = f"{nurse.full_name}({nurse.age}岁) 本周期排了 {n_cnt} 个大夜，超出高龄关怀建议上限 {senior_night_cap} 个"
            comments.append(f"大夜偏多({n_cnt}次，建议≤{senior_night_cap}次)")
            violations.append(
                AuditViolationDTO(
                    code="W-AGE",
                    severity="WARNING",
                    category="年龄人文关怀",
                    message=msg,
                    nurse_id=nurse.nurse_id,
                    nurse_name=nurse.full_name,
                )
            )

        if nurse.is_in_recovery() and tot_cnt > math.ceil(avg_shifts_all):
            recovery_overload_cnt += 1
            comments.append("康复期总班数偏高，建议减负")
            violations.append(
                AuditViolationDTO(
                    code="W-REC",
                    severity="WARNING",
                    category="特殊状态关怀",
                    message=f"{nurse.full_name} 处于病后康复保护期，但排班 {tot_cnt} 次高于全科均值 {avg_shifts_all:.1f}",
                    nurse_id=nurse.nurse_id,
                    nurse_name=nurse.full_name,
                )
            )

        if nurse.recent_urgent_cover_cnt >= 2 and (n_cnt >= 3 or tot_cnt > avg_shifts_all + 1):
            burnout_warning_cnt += 1
            comments.append(f"近期已应急顶班 {nurse.recent_urgent_cover_cnt} 次，注意防过劳")
            violations.append(
                AuditViolationDTO(
                    code="W-BURNOUT",
                    severity="WARNING",
                    category="防过劳预警",
                    message=f"{nurse.full_name} 近30天已临时顶班 {nurse.recent_urgent_cover_cnt} 次，本周期负荷仍偏高，谨防“鞭打快牛”",
                    nurse_id=nurse.nurse_id,
                    nurse_name=nurse.full_name,
                )
            )

        if has_voluntary_swap:
            comments.append("含本人自愿协议换班，已豁免相关节律扣分")
        if frag_r - waive_r >= 2:
            comments.append(f"出现 {frag_r} 次“上-休-上”碎休，连续休整不足")
        if frag_w - waive_w >= 2:
            comments.append(f"出现 {frag_w} 次单日碎班")

        # Personal fatigue index (0 - 100)
        weighted_load = (
            d_cnt * templates["D"].workload_weight
            + e_cnt * templates["E"].workload_weight
            + n_cnt * templates["N"].workload_weight
        )
        expected_max_load = max(1.0, (num_days / 2.0) * 1.35)
        base_fatigue = (weighted_load / expected_max_load) * 65.0
        extra_fatigue = (
            (frag_r - waive_r) * 7.0
            + (frag_w - waive_w) * 3.5
            + max(0, max_consec - policy.max_consecutive_days) * 20.0
            + (personal_anti_cw - waive_cw) * 6.0
            + nurse.recent_urgent_cover_cnt * 4.0
            + (6.0 if nurse.age >= policy.senior_age_threshold and n_cnt > 0 else 0.0)
        )
        fatigue_idx = round(min(100.0, max(0.0, base_fatigue + extra_fatigue)), 1)
        fatigue_lvl = "RED" if fatigue_idx >= 78 else ("YELLOW" if fatigue_idx >= 60 else "GREEN")

        if not comments:
            if fatigue_lvl == "GREEN":
                comments.append("节律舒畅、负荷均衡，关怀到位")
            else:
                comments.append("总体合规，可适当留意夜班与连休节奏")

        nurse_wellbeing_list.append(
            NurseWellbeingDTO(
                nurse_id=nurse.nurse_id,
                nurse_name=nurse.full_name,
                age=nurse.age,
                nursing_level=nurse.nursing_level,
                care_tags=nurse.care_tags(policy),
                total_shifts=tot_cnt,
                total_hours=tot_cnt * 8,
                day_shifts=d_cnt,
                evening_shifts=e_cnt,
                night_shifts=n_cnt,
                weekend_shifts=wknd_cnt,
                max_consecutive_days=max_consec,
                fragmented_work_days=frag_w,
                fragmented_rest_days=frag_r,
                min_rest_hours=min_gap,
                fatigue_index=fatigue_idx,
                fatigue_level=fatigue_lvl,
                humanity_comment="；".join(comments),
            )
        )

    # Dimension 1: "上2休2" Rhythm Quality (25 pts) - uses penalized counts after voluntary swap waiver
    rhythm_deduct = penalized_frag_work * 1.2 + penalized_frag_rest * 2.5
    dim_rhythm = round(max(0.0, 25.0 - rhythm_deduct), 1)
    if penalized_frag_rest > 0:
        suggestions.append(f"全表存在 {penalized_frag_rest} 处非自愿“上-休-上”单日碎休，建议通过同班互换合并为连续 2 天完整休息。")

    # Dimension 2: Night & Weekend & Total Workload Fairness (20 pts)
    work_spread = (max(std_work_counts) - min(std_work_counts)) if len(std_work_counts) >= 2 else 0
    night_spread = (max(young_night_counts) - min(young_night_counts)) if len(young_night_counts) >= 2 else 0
    wknd_spread = (max(std_weekend_counts) - min(std_weekend_counts)) if len(std_weekend_counts) >= 2 else 0
    fair_deduct = max(0, work_spread - 1) * 4.0 + max(0, night_spread - 1) * 4.5 + max(0, wknd_spread - 1) * 2.5
    dim_fairness = round(max(0.0, 20.0 - fair_deduct), 1)
    if night_spread > 1:
        suggestions.append(f"青年夜班群体大夜极差达 {night_spread} 次，建议将大夜最多与最少者进行 1 对 1 白/夜互换。")
    if work_spread > 1:
        suggestions.append(f"常规护士总班次极差达 {work_spread} 个班（{work_spread * 8}小时），建议均衡工时。")

    # Dimension 3: Biological Clock Clockwise Friendliness (15 pts)
    dim_bioclock = round(max(0.0, 15.0 - penalized_anti_cw * 2.5), 1)
    if penalized_anti_cw > 0:
        suggestions.append(f"检测到 {penalized_anti_cw} 次非自愿逆时针跨班切换，建议优先保持连续 2 天同班种（白白/小夜小夜/大夜大夜）。")

    # Dimension 4: Age & Special Care Protection (20 pts)
    care_deduct = senior_night_excess_cnt * 5.0 + recovery_overload_cnt * 6.0
    dim_care = round(max(0.0, 20.0 - care_deduct), 1)
    if senior_night_excess_cnt > 0:
        suggestions.append("部分 45 岁以上高龄护士大夜偏多，建议优先由 35 岁以下骨干分担大夜，高龄骨干侧重白班与带教。")

    # Dimension 5: Capability Pairing & Balance across Days (10 pts)
    cap_imbalance_penalty = 0.0
    for s, caps in cap_by_shift_type.items():
        if len(caps) >= 2:
            spread = max(caps) - min(caps)
            if spread > 3.0:
                cap_imbalance_penalty += (spread - 3.0) * 1.2
    dim_capability = round(max(0.0, 10.0 - cap_imbalance_penalty), 1)

    # Dimension 6: Anti-Burnout & Ledger Health (10 pts)
    dim_burnout = round(max(0.0, 10.0 - burnout_warning_cnt * 3.5), 1)

    waiver_suffix = f"（含 {waived_rhythm_cnt} 处自愿协议换班已豁免）" if waived_rhythm_cnt > 0 else ""
    dimensions = [
        AuditDimensionScore("rhythm", "上2休2节律贴合度", dim_rhythm, 25.0, f"碎班 {total_frag_work} 处，碎休 {total_frag_rest} 处{waiver_suffix}"),
        AuditDimensionScore("fairness", "夜班与工时公平度", dim_fairness, 20.0, f"总班极差 {work_spread}，大夜极差 {night_spread}，周末极差 {wknd_spread}"),
        AuditDimensionScore("bioclock", "生物钟顺时针友好度", dim_bioclock, 15.0, f"逆向跨班切换 {anti_clockwise_cnt} 次（计分 {penalized_anti_cw} 次）"),
        AuditDimensionScore("care", "年龄与特殊人群关怀度", dim_care, 20.0, f"高龄超夜班 {senior_night_excess_cnt} 次，康复超负荷 {recovery_overload_cnt} 人"),
        AuditDimensionScore("capability", "能力强弱搭配均衡度", dim_capability, 10.0, "跨天单班综合能力分布平滑度"),
        AuditDimensionScore("burnout", "应急防过劳与工时守恒", dim_burnout, 10.0, f"防鞭打快牛预警 {burnout_warning_cnt} 人"),
    ]

    if voluntary_swap_nurse_cnt > 0 and hard_violation_cnt == 0:
        suggestions.append(
            f"已有 {voluntary_swap_nurse_cnt} 名护士完成自愿协议换班：临床安全硬约束 100% 通过，因本人生活需求产生的节律微差已自动人文豁免，不影响科室评级。"
        )

    humanity_score = round(sum(d.score for d in dimensions), 1)
    is_valid = hard_violation_cnt == 0
    if not is_valid:
        grade = "FAIL"
        suggestions.insert(0, f"存在 {hard_violation_cnt} 项临床有效性硬违规，发布已阻断，请优先修复标红冲突项。")
    elif humanity_score >= 92:
        grade = "S"
    elif humanity_score >= 82:
        grade = "A"
    elif humanity_score >= 70:
        grade = "B"
    else:
        grade = "C"

    if is_valid and not suggestions:
        suggestions.append("当前排班表零硬违规且人性化关怀得分优秀，建议直接发布。")

    warning_cnt = sum(1 for v in violations if v.severity == "WARNING")
    return AuditReportDTO(
        is_valid=is_valid,
        hard_violation_cnt=hard_violation_cnt,
        warning_cnt=warning_cnt,
        humanity_score=humanity_score,
        grade=grade,
        dimension_scores=dimensions,
        violations=violations,
        nurse_wellbeing=nurse_wellbeing_list,
        suggestions=suggestions,
    )
