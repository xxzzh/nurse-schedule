from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.engine import audit_schedule, compute_emergency_swap_plans, generate_schedule
from app.models.orm import (
    Department,
    NurseProfile,
    NurseUnavailability,
    NurseWorkLedger,
    ScheduleAuditLog,
    SchedulePlan,
    ScheduleSlot,
    ShiftTemplate,
    SwapRequest,
    User,
    utcnow,
)
from app.services.engine_adapter import (
    load_dept_nurses,
    load_dept_policy,
    load_plan_slots_dto,
    load_shift_templates,
    load_unavailabilities,
    refresh_plan_snapshot_hash,
    save_audit_report,
    serialize_swap_plan,
)
from app.services.notification_hub import enqueue_notification


SEED_NURSES = [
    # (emp_no, name, phone, age, years, level, em, wl, cm, mentor, preg, lact, no_n, rec, flt, commute, notes)
    ("N001", "张淑敏", "13800001001", 51, 28, "N4", 5, 4, 5, True, False, False, True, False, False, 20, "资深质控带教老师，高龄特批免大夜，白班定海神针"),
    ("N002", "王桂兰", "13800001002", 47, 23, "N3", 4, 4, 5, True, False, False, False, False, False, 25, "47岁高龄骨干，大夜尽量控制在每月2次以内，优先负责白班带教"),
    ("N003", "刘秀英", "13800001003", 46, 21, "N3", 4, 4, 4, True, False, False, False, False, False, 28, "46岁主管护师，沟通稳重，注意高龄夜班频次保护"),
    ("N004", "陈静", "13800001004", 38, 15, "N3", 5, 5, 4, True, False, False, False, False, False, 18, "抢救核心主力，抗压极强，适合危重夜班把关"),
    ("N005", "赵晓梅", "13800001005", 35, 12, "N3", 5, 4, 5, True, False, False, False, False, False, 22, "责任组长，善于处理疑难家属沟通"),
    ("N006", "周婷婷", "13800001006", 34, 10, "N2", 4, 5, 4, True, False, False, False, False, False, 15, "白班输液与医嘱执行效率高"),
    ("N007", "吴丽华", "13800001007", 32, 9, "N2", 4, 4, 4, True, False, False, False, False, False, 25, "综合能力均衡，可带新人"),
    ("N008", "徐丹", "13800001008", 31, 8, "N2", 4, 4, 4, False, False, True, False, False, False, 20, "哺乳期保护中，免大夜班，照顾稳定白班/小夜节律"),
    ("N009", "李雪", "13800001009", 28, 6, "N2", 5, 5, 4, True, False, False, False, False, False, 12, "青年全能骨干，住医院附近宿舍，应急响应快"),
    ("N010", "孙悦", "13800001010", 27, 5, "N2", 4, 4, 4, False, True, False, False, False, False, 25, "孕期重点保护：绝对禁排大夜、禁止突发顶班"),
    ("N011", "马晓琳", "13800001011", 27, 5, "N2", 4, 5, 4, False, False, False, False, False, False, 15, "操作干练，可独立值守大夜"),
    ("N012", "胡雅楠", "13800001012", 26, 4, "N2", 4, 4, 4, False, False, False, False, False, True, 10, "科室机动备班成员，住得近，应急顶班优先考虑"),
    ("N013", "郭佳琪", "13800001013", 26, 4, "N2", 4, 4, 5, False, False, False, False, False, True, 12, "科室机动备班成员，沟通协调能力突出"),
    ("N014", "林诗涵", "13800001014", 25, 3, "N1", 3, 4, 4, False, False, False, False, False, False, 20, "成长迅速，需搭配N2+骨干值夜"),
    ("N015", "黄思琪", "13800001015", 24, 2, "N1", 3, 4, 3, False, False, False, False, False, False, 22, "执行力好，夜班需骨干搭档"),
    ("N016", "郑梦瑶", "13800001016", 24, 2, "N1", 3, 3, 4, False, False, False, False, True, False, 30, "术后康复低负荷保护期，免大夜，注意减轻班次密度"),
    ("N017", "何雨欣", "13800001017", 23, 1, "N1", 3, 3, 4, False, False, False, False, False, False, 25, "入职1年，白班穿刺熟练度提升中"),
    ("N018", "宋可心", "13800001018", 22, 0, "N0", 2, 3, 3, False, False, False, False, False, False, 15, "规培新人：硬约束必须与带教老师同班，严禁单独值班"),
]

SHIFT_CN = {"D": "白班", "E": "小夜班", "N": "大夜班"}


def seed_initial_data(db: Session) -> None:
    """
    Idempotently seed department, 1 Head Nurse, 1 Nursing Director, all 18 Nurses with full profiles,
    unavailabilities, a published 14-day CP-SAT schedule, and rich realistic demo workflow records
    (1 pending emergency swap waiting for Head Nurse approval + 1 completed swap with work ledger & notifications).
    """
    existing = db.scalar(select(Department).where(Department.code == "CARDIO_01"))
    if existing is not None:
        return

    dept = Department(
        code="CARDIO_01",
        name="心内科一病区",
        schedule_policy={
            "min_rest_hours": 16,
            "max_consecutive_days": 2,
            "target_work_days": 2,
            "target_rest_days": 2,
            "senior_age_threshold": 45,
            "senior_max_night_per_month": 2,
            "urgent_lead_hours": 2,
        },
    )
    db.add(dept)
    db.flush()

    templates = [
        ShiftTemplate(
            dept_id=dept.id, shift_code="D", shift_name="白班", start_hour=8, end_hour=16,
            required_count=3, min_senior_count=1, min_total_capability=9.0, workload_weight=1.3,
        ),
        ShiftTemplate(
            dept_id=dept.id, shift_code="E", shift_name="小夜班", start_hour=16, end_hour=24,
            required_count=2, min_senior_count=1, min_total_capability=6.0, workload_weight=1.1,
        ),
        ShiftTemplate(
            dept_id=dept.id, shift_code="N", shift_name="大夜班", start_hour=0, end_hour=8,
            required_count=2, min_senior_count=1, min_total_capability=6.2, workload_weight=1.5,
        ),
    ]
    db.add_all(templates)

    admin_pwd = hash_password("admin123")
    nurse_pwd = hash_password("nurse123")

    head_nurse = User(
        employee_no="HN001",
        password_hash=admin_pwd,
        full_name="林秀芳",
        phone="13900000001",
        role="HEAD_NURSE",
        dept_id=dept.id,
    )
    director = User(
        employee_no="DIR001",
        password_hash=admin_pwd,
        full_name="郭明慧",
        phone="13900000002",
        role="DIRECTOR",
        dept_id=dept.id,
    )
    db.add_all([head_nurse, director])
    db.flush()

    today = date.today()
    recovery_end = today + timedelta(days=20)
    emp_to_user: dict[str, User] = {}

    for row in SEED_NURSES:
        emp_no, name, phone, age, years, level, em, wl, cm, mentor, preg, lact, no_n, rec, flt, commute, notes = row
        u = User(
            employee_no=emp_no,
            password_hash=nurse_pwd,
            full_name=name,
            phone=phone,
            role="NURSE",
            dept_id=dept.id,
        )
        db.add(u)
        db.flush()
        emp_to_user[emp_no] = u
        db.add(
            NurseProfile(
                user_id=u.id,
                age=age,
                years_of_service=years,
                nursing_level=level,
                emergency_skill=em,
                workload_capacity=wl,
                communication_skill=cm,
                can_mentor=mentor,
                is_pregnant=preg,
                is_lactating=lact,
                no_night_shift=no_n,
                is_recovery=rec,
                recovery_until=recovery_end if rec else None,
                is_float_pool=flt,
                commute_minutes=commute,
                recent_urgent_cover_cnt=1 if emp_no == "N012" else 0,
                head_nurse_notes=notes,
                updated_by=head_nurse.id,
            )
        )

    # Pre-seed 2 realistic personal unavailabilities (training & family event)
    db.add_all([
        NurseUnavailability(
            nurse_id=emp_to_user["N014"].id,
            target_date=today + timedelta(days=5),
            shift_code="ALL",
            reason_type="TRAINING",
            is_hard_constraint=True,
            approved_by=head_nurse.id,
        ),
        NurseUnavailability(
            nurse_id=emp_to_user["N006"].id,
            target_date=today + timedelta(days=8),
            shift_code="ALL",
            reason_type="FAMILY_EVENT",
            is_hard_constraint=True,
            approved_by=head_nurse.id,
        ),
    ])
    db.flush()

    # Generate & publish initial 14-day schedule for all 18 nurses
    start_d = today
    end_d = today + timedelta(days=13)
    nurses_dto = load_dept_nurses(db, dept.id)
    policy_dto = load_dept_policy(dept)
    tpl_dto = load_shift_templates(db, dept.id)
    unavails_dto = load_unavailabilities(db, [n.nurse_id for n in nurses_dto], start_d, end_d)

    gen = generate_schedule(
        nurses_dto, start_d, end_d,
        policy=policy_dto, templates=tpl_dto, unavailabilities=unavails_dto, max_time_seconds=4.5,
    )
    if gen.status in ("OPTIMAL", "FEASIBLE"):
        plan = SchedulePlan(
            dept_id=dept.id,
            plan_name=f"{dept.name} 14天智能排班表 ({start_d.strftime('%m/%d')}~{end_d.strftime('%m/%d')})",
            start_date=start_d,
            end_date=end_d,
            status="PUBLISHED",
            created_by=head_nurse.id,
            published_at=utcnow(),
        )
        db.add(plan)
        db.flush()

        for sl in gen.slots:
            db.add(
                ScheduleSlot(
                    plan_id=plan.id,
                    dept_id=dept.id,
                    nurse_id=sl.nurse_id,
                    shift_date=sl.shift_date,
                    shift_code=sl.shift_code,
                    status="ACTIVE",
                    is_locked=False,
                    source_type="AUTO",
                )
            )
        db.flush()
        refresh_plan_snapshot_hash(db, plan)
        audit_res = audit_schedule(
            nurses_dto, gen.slots, start_d, end_d,
            policy=policy_dto, templates=tpl_dto, unavailabilities=unavails_dto,
        )
        save_audit_report(db, plan, audit_res, triggered_by=head_nurse.id)

        db.add(
            ScheduleAuditLog(
                dept_id=dept.id,
                actor_id=head_nurse.id,
                action="GENERATE_AND_PUBLISH_PLAN",
                target_type="schedule_plan",
                target_id=plan.id,
                detail={
                    "nurse_count": len(nurses_dto),
                    "slot_count": len(gen.slots),
                    "humanity_score": audit_res.humanity_score,
                    "grade": audit_res.grade,
                },
            )
        )

        # Seed realistic historical ledger & notification for N012 (float pool cover) & N015
        n012 = emp_to_user["N012"]
        n015 = emp_to_user["N015"]
        db.add_all([
            NurseWorkLedger(
                dept_id=dept.id,
                nurse_id=n012.id,
                change_hours=8.0,
                entry_type="URGENT_COVER_CREDIT",
                remark="上周期应急顶班支援（机动备班），享有优先调休权",
            ),
            NurseWorkLedger(
                dept_id=dept.id,
                nurse_id=n015.id,
                change_hours=-8.0,
                entry_type="EMERGENCY_LEAVE_DEBT",
                remark="上周期突发感冒班前请假",
            ),
            NurseWorkLedger(
                dept_id=dept.id,
                nurse_id=n015.id,
                change_hours=8.0,
                entry_type="AUTO_MAKEUP_CREDIT",
                remark="已完成智能补班抵扣平账",
            ),
        ])

        enqueue_notification(
            db=db,
            recipient_id=n012.id,
            event_type="COVER_ASSIGNED",
            title="上周期应急顶班贡献已入账（+8h 优先调休积分）",
            payload={"message": "感谢您上周期及时支援应急顶班，+8小时调休积分已记入您的工时账本，本周期已自动降低您的夜班与顶班负荷。"},
        )
        enqueue_notification(
            db=db,
            recipient_id=n015.id,
            event_type="SWAP_APPROVED",
            title="新周期 14 天个人排班已发布（工时已平账）",
            payload={"message": "您的个人排班表已更新，上周期欠班已自动平账，请注意查收新周期班次。"},
        )

        # Seed 1 live PENDING emergency leave request from N011 (马晓琳) with pre-computed Top-3 plans
        # (We use N011 instead of N009 so E2E tests using N009 stay completely clean!)
        n011 = emp_to_user["N011"]
        n011_slot = db.scalar(
            select(ScheduleSlot)
            .where(
                ScheduleSlot.plan_id == plan.id,
                ScheduleSlot.nurse_id == n011.id,
                ScheduleSlot.status == "ACTIVE",
                ScheduleSlot.shift_date >= today + timedelta(days=1),
            )
            .order_by(ScheduleSlot.shift_date.asc())
            .limit(1)
        )
        if n011_slot is not None:
            all_slots_dto = load_plan_slots_dto(db, plan.id)
            app_dto = next(n for n in nurses_dto if n.nurse_id == n011.id)
            t_slot_dto = next(s for s in all_slots_dto if s.slot_id == n011_slot.id)
            cand_plans = compute_emergency_swap_plans(
                applicant=app_dto,
                target_slot=t_slot_dto,
                nurses=nurses_dto,
                all_slots=all_slots_dto,
                plan_start_date=start_d,
                plan_end_date=end_d,
                policy=policy_dto,
                templates=tpl_dto,
                unavailabilities=unavails_dto,
                urgency_level="URGENT",
                max_plans=3,
            )
            swap_demo = SwapRequest(
                idempotency_key="seed-demo-swap-n011",
                dept_id=dept.id,
                plan_id=plan.id,
                applicant_id=n011.id,
                target_slot_id=n011_slot.id,
                urgency_level="URGENT",
                reason="家中老人今晨突发高血压需陪同急诊，申请今日休息并接受系统智能调班补回",
                status="CALCULATED" if any(p.alert_level == "GREEN" for p in cand_plans) else "NO_SOLUTION",
                snapshot_hash=plan.dept_version_hash,
                candidate_plans=[serialize_swap_plan(p) for p in cand_plans],
            )
            db.add(swap_demo)
            db.flush()

            enqueue_notification(
                db=db,
                recipient_id=head_nurse.id,
                event_type="SWAP_REQUESTED",
                title=f"【紧急】待审批请假：{n011.full_name} ({n011_slot.shift_date} {SHIFT_CN.get(n011_slot.shift_code, '')})",
                payload={
                    "swap_request_id": swap_demo.id,
                    "message": f"{n011.full_name} 提交了班前临时请假，系统已预计算 {len(cand_plans)} 套顶班+补班方案，请前往“突发请假审批中心”处理。",
                },
            )

    db.commit()
