from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.engine import audit_schedule, generate_schedule
from app.models.orm import (
    Department,
    NurseProfile,
    SchedulePlan,
    ScheduleSlot,
    ShiftTemplate,
    User,
    utcnow,
)
from app.services.engine_adapter import (
    load_dept_nurses,
    load_dept_policy,
    load_shift_templates,
    refresh_plan_snapshot_hash,
    save_audit_report,
)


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


def seed_initial_data(db: Session) -> None:
    """Idempotently seed department, users, realistic 18-nurse profiles, shift templates, and initial 14-day schedule."""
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

    # Shift templates (3 shifts x 8h = 24h)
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
                head_nurse_notes=notes,
                updated_by=head_nurse.id,
            )
        )

    db.flush()

    # Generate & publish an initial 14-day schedule starting today so both portals have live data immediately
    start_d = today
    end_d = today + timedelta(days=13)
    nurses_dto = load_dept_nurses(db, dept.id)
    policy_dto = load_dept_policy(dept)
    tpl_dto = load_shift_templates(db, dept.id)

    gen = generate_schedule(nurses_dto, start_d, end_d, policy=policy_dto, templates=tpl_dto, max_time_seconds=4.0)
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
        audit_res = audit_schedule(nurses_dto, gen.slots, start_d, end_d, policy=policy_dto, templates=tpl_dto)
        save_audit_report(db, plan, audit_res, triggered_by=head_nurse.id)

    db.commit()
