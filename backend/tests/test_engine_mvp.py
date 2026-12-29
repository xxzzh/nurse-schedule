from datetime import date, timedelta

from app.engine import (
    DeptPolicyDTO,
    NurseProfileDTO,
    SlotDTO,
    UnavailabilityDTO,
    audit_schedule,
    compute_emergency_swap_plans,
    generate_schedule,
)
from app.engine.rescheduler import _apply_mutations_in_memory


def build_realistic_ward_18() -> list[NurseProfileDTO]:
    """Build a realistic 18-nurse clinical department covering N0-N4, 22-52 yrs, special care & float pool."""
    return [
        # 高龄资深专家/主管护师 (45+ 岁)
        NurseProfileDTO(1, "N001", "张淑敏", 51, 28, "N4", 5, 4, 5, can_mentor=True, no_night_shift=True),
        NurseProfileDTO(2, "N002", "王桂兰", 47, 23, "N3", 4, 4, 5, can_mentor=True),
        NurseProfileDTO(3, "N003", "刘秀英", 46, 21, "N3", 4, 4, 4, can_mentor=True),
        # 中坚骨干 (32-42 岁, N3/N2)
        NurseProfileDTO(4, "N004", "陈静", 38, 15, "N3", 5, 5, 4, can_mentor=True),
        NurseProfileDTO(5, "N005", "赵晓梅", 35, 12, "N3", 5, 4, 5, can_mentor=True),
        NurseProfileDTO(6, "N006", "周婷婷", 34, 10, "N2", 4, 5, 4, can_mentor=True),
        NurseProfileDTO(7, "N007", "吴丽华", 32, 9, "N2", 4, 4, 4, can_mentor=True),
        NurseProfileDTO(8, "N008", "徐丹", 31, 8, "N2", 4, 4, 4, is_lactating=True),  # 哺乳期免大夜
        # 青年骨干 (26-30 岁, N2)
        NurseProfileDTO(9, "N009", "李雪", 28, 6, "N2", 5, 5, 4, can_mentor=True, commute_minutes=12),
        NurseProfileDTO(10, "N010", "孙悦", 27, 5, "N2", 4, 4, 4, is_pregnant=True),  # 孕期硬保护
        NurseProfileDTO(11, "N011", "马晓琳", 27, 5, "N2", 4, 5, 4, commute_minutes=15),
        NurseProfileDTO(12, "N012", "胡雅楠", 26, 4, "N2", 4, 4, 4, is_float_pool=True, commute_minutes=10),
        NurseProfileDTO(13, "N013", "郭佳琪", 26, 4, "N2", 4, 4, 5, is_float_pool=True, commute_minutes=12),
        # 青年初级与规培 (22-25 岁, N1/N0)
        NurseProfileDTO(14, "N014", "林诗涵", 25, 3, "N1", 3, 4, 4),
        NurseProfileDTO(15, "N015", "黄思琪", 24, 2, "N1", 3, 4, 3),
        NurseProfileDTO(16, "N016", "郑梦瑶", 24, 2, "N1", 3, 3, 4, is_recovery=True, recovery_until=date(2027, 1, 15)),
        NurseProfileDTO(17, "N017", "何雨欣", 23, 1, "N1", 3, 3, 4),
        NurseProfileDTO(18, "N018", "宋可心", 22, 0, "N0", 2, 3, 3),  # 规培新人，强制老带新
    ]


def test_cpsat_initial_schedule_and_humanity_audit():
    nurses = build_realistic_ward_18()
    policy = DeptPolicyDTO()
    start = date(2027, 1, 1)
    end = date(2027, 1, 14)

    unavails = [
        UnavailabilityDTO(nurse_id=9, target_date=date(2027, 1, 6), shift_code="ALL", reason_type="ANNUAL_LEAVE", is_hard_constraint=True),
    ]

    result = generate_schedule(nurses, start, end, policy=policy, unavailabilities=unavails, max_time_seconds=5.0)
    assert result.status in ("OPTIMAL", "FEASIBLE"), f"Solver failed: {result.message}"
    assert len(result.slots) == 14 * 7  # 3 D + 2 E + 2 N per day

    # Run dual-dimension auditor
    report = audit_schedule(nurses, result.slots, start, end, policy=policy, unavailabilities=unavails)
    assert report.is_valid, f"Hard violations found: {[v.message for v in report.violations if v.severity == 'ERROR']}"
    assert report.hard_violation_cnt == 0
    assert report.humanity_score >= 82.0, f"Humanity score too low: {report.humanity_score}, dims={report.dimension_scores}"
    assert report.grade in ("S", "A")

    # Verify pregnant / lactating / no_night / recovery nurses have zero big night shifts
    protected_ids = {1, 8, 10, 16}
    for sl in result.slots:
        if sl.nurse_id in protected_ids:
            assert sl.shift_code != "N", f"Protected nurse {sl.nurse_id} assigned night shift on {sl.shift_date}"

    # Verify nurse 9's annual leave respected
    assert not any(sl.nurse_id == 9 and sl.shift_date == date(2027, 1, 6) for sl in result.slots)

    # Verify every nurse obeys <=2 consecutive days and >=16h rest
    for wb in report.nurse_wellbeing:
        assert wb.max_consecutive_days <= 2
        if wb.min_rest_hours is not None:
            assert wb.min_rest_hours >= 16


def test_emergency_swap_rescheduler_end_to_end():
    nurses = build_realistic_ward_18()
    policy = DeptPolicyDTO()
    start = date(2027, 1, 1)
    end = date(2027, 1, 14)

    base = generate_schedule(nurses, start, end, policy=policy, max_time_seconds=4.0)
    assert base.status in ("OPTIMAL", "FEASIBLE")

    # Pick a night shift around day 4 (2027-01-04) and simulate sudden emergency leave
    target_slot = next(sl for sl in base.slots if sl.shift_date == date(2027, 1, 4) and sl.shift_code == "N")
    applicant = next(n for n in nurses if n.nurse_id == target_slot.nurse_id)

    plans = compute_emergency_swap_plans(
        applicant=applicant,
        target_slot=target_slot,
        nurses=nurses,
        all_slots=base.slots,
        plan_start_date=start,
        plan_end_date=end,
        policy=policy,
        urgency_level="NORMAL",
        max_plans=3,
    )

    assert len(plans) >= 1
    top_plan = plans[0]
    assert top_plan.alert_level == "GREEN"
    assert top_plan.cover_nurse_id is not None
    assert top_plan.cover_nurse_id != applicant.nurse_id
    # Cover nurse must NOT be pregnant / lactating / no-night
    assert top_plan.cover_nurse_id not in {1, 8, 10, 16}

    # Apply top plan mutations and re-audit the ENTIRE 14-day schedule -> MUST remain 100% hard-valid!
    mutated_slots = _apply_mutations_in_memory(base.slots, top_plan.mutations)
    post_audit = audit_schedule(nurses, mutated_slots, start, end, policy=policy)
    assert post_audit.is_valid, f"Post-swap audit failed: {[v.message for v in post_audit.violations if v.severity == 'ERROR']}"
    # Confirm applicant is resting on 2027-01-04
    assert not any(
        sl.status == "ACTIVE" and sl.nurse_id == applicant.nurse_id and sl.shift_date == date(2027, 1, 4)
        for sl in mutated_slots
    )


def test_auditor_catches_clinical_and_humanity_violations():
    nurses = build_realistic_ward_18()
    policy = DeptPolicyDTO()
    start = date(2027, 1, 1)
    end = date(2027, 1, 3)

    # Deliberately construct bad slots:
    # 1. Pregnant nurse #10 assigned Night shift -> H-07
    # 2. Nurse #9 assigned E on Jan 1 -> D on Jan 2 (only 8h rest!) -> H-03
    # 3. Nurse #4 assigned D on Jan 1, Jan 2, Jan 3 (3 consecutive days!) -> H-04
    # 4. Trainee N0 #18 works Jan 3 E without mentor -> H-05
    bad_slots = [
        SlotDTO(10, date(2027, 1, 1), "N"),
        SlotDTO(9, date(2027, 1, 1), "E"),
        SlotDTO(9, date(2027, 1, 2), "D"),
        SlotDTO(4, date(2027, 1, 1), "D"),
        SlotDTO(4, date(2027, 1, 2), "D"),
        SlotDTO(4, date(2027, 1, 3), "D"),
        SlotDTO(18, date(2027, 1, 3), "E"),
    ]

    report = audit_schedule(nurses, bad_slots, start, end, policy=policy)
    assert not report.is_valid
    assert report.grade == "FAIL"
    codes = {v.code for v in report.violations if v.severity == "ERROR"}
    assert "H-03" in codes  # <16h rest
    assert "H-04" in codes  # >2 consecutive days
    assert "H-05" in codes  # missing mentor / seniority
    assert "H-07" in codes  # pregnant on night shift
