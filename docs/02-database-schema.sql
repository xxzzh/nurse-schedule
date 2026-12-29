-- ============================================================================
-- 护士智能排班与应急调班系统 - PostgreSQL 生产级建表 DDL
-- 版本: v1.0
-- 特性:
--   1. 支持多科室、双角色权限隔离（NURSE / HEAD_NURSE / DIRECTOR）
--   2. 支持护士多维画像（年龄、护理层级、办事能力、特殊人文关怀标签）
--   3. 使用 btree_gist 排他约束从数据库物理层面杜绝同一护士时间重叠排班
--   4. 全链路乐观锁(version) + 幂等键 + 本地消息表(Outbox)保障高并发强一致
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "btree_gist";

-- ----------------------------------------------------------------------------
-- 1. 科室表 (departments)
-- ----------------------------------------------------------------------------
CREATE TABLE departments (
    id                  BIGSERIAL PRIMARY KEY,
    code                VARCHAR(32) NOT NULL UNIQUE,
    name                VARCHAR(100) NOT NULL,
    -- 排班核心配置（JSONB 便于按科室灵活定制）
    -- 示例: {"min_rest_hours": 16, "max_consecutive_days": 2, "senior_age_threshold": 45,
    --        "senior_max_night_per_month": 2, "urgent_lead_hours": 2}
    schedule_policy     JSONB NOT NULL DEFAULT '{
        "min_rest_hours": 16,
        "max_consecutive_days": 2,
        "target_work_days": 2,
        "target_rest_days": 2,
        "senior_age_threshold": 45,
        "senior_max_night_per_month": 2,
        "urgent_lead_hours": 2
    }'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ----------------------------------------------------------------------------
-- 2. 系统用户表 (users) - 认证与 RBAC 角色隔离
-- ----------------------------------------------------------------------------
CREATE TABLE users (
    id                  BIGSERIAL PRIMARY KEY,
    employee_no         VARCHAR(32) NOT NULL UNIQUE,          -- 工号（登录账号）
    password_hash       VARCHAR(255) NOT NULL,
    full_name           VARCHAR(64) NOT NULL,
    phone               VARCHAR(32),
    role                VARCHAR(20) NOT NULL CHECK (role IN ('NURSE', 'HEAD_NURSE', 'DIRECTOR')),
    dept_id             BIGINT NOT NULL REFERENCES departments(id),
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_users_dept_role ON users(dept_id, role);

-- ----------------------------------------------------------------------------
-- 3. 护士多维画像表 (nurse_profiles) - 仅护士长/领导可见可编辑，普通护士不可见
-- ----------------------------------------------------------------------------
CREATE TABLE nurse_profiles (
    user_id                 BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    age                     SMALLINT NOT NULL CHECK (age BETWEEN 18 AND 65),
    years_of_service        SMALLINT NOT NULL DEFAULT 0 CHECK (years_of_service >= 0),
    nursing_level           VARCHAR(8) NOT NULL CHECK (nursing_level IN ('N0', 'N1', 'N2', 'N3', 'N4')),

    -- 办事与工作能力强度维度（1~5分，由护士长后台动态标记）
    emergency_skill         SMALLINT NOT NULL DEFAULT 3 CHECK (emergency_skill BETWEEN 1 AND 5),     -- 应急抢救/抗压
    workload_capacity       SMALLINT NOT NULL DEFAULT 3 CHECK (workload_capacity BETWEEN 1 AND 5),   -- 高强度操作效率
    communication_skill     SMALLINT NOT NULL DEFAULT 3 CHECK (communication_skill BETWEEN 1 AND 5), -- 沟通协调能力
    can_mentor              BOOLEAN NOT NULL DEFAULT FALSE,                                          -- 是否具备带教资格

    -- 人文关怀与特殊保护标记
    is_pregnant             BOOLEAN NOT NULL DEFAULT FALSE,       -- 孕期（硬保护：免大夜/免紧急顶班）
    is_lactating            BOOLEAN NOT NULL DEFAULT FALSE,       -- 哺乳期（免大夜/稳定班次）
    no_night_shift          BOOLEAN NOT NULL DEFAULT FALSE,       -- 护士长特批免大夜班
    is_recovery             BOOLEAN NOT NULL DEFAULT FALSE,       -- 病后康复/低强度保护期
    recovery_until          DATE,                                 -- 康复保护截止日
    is_float_pool           BOOLEAN NOT NULL DEFAULT FALSE,       -- 是否属于机动/备班池成员
    commute_minutes         SMALLINT NOT NULL DEFAULT 30,         -- 通勤分钟数（极短紧急调班参考）

    -- 历史公平性统计快照（用于软约束均衡）
    recent_urgent_cover_cnt INT NOT NULL DEFAULT 0,               -- 近30天临时顶班次数
    head_nurse_notes        TEXT,                                 -- 护士长私密备注（严禁下发至普通护士端）
    updated_by              BIGINT REFERENCES users(id),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ----------------------------------------------------------------------------
-- 4. 班次模板与科室班次需求表 (shift_templates)
-- ----------------------------------------------------------------------------
CREATE TABLE shift_templates (
    id                      BIGSERIAL PRIMARY KEY,
    dept_id                 BIGINT NOT NULL REFERENCES departments(id),
    shift_code              VARCHAR(8) NOT NULL CHECK (shift_code IN ('D', 'E', 'N')),
    shift_name              VARCHAR(32) NOT NULL,                 -- 白班 / 小夜班 / 大夜班
    start_time              TIME NOT NULL,                        -- 08:00 / 16:00 / 00:00
    end_time                TIME NOT NULL,                        -- 16:00 / 24:00 / 08:00
    duration_hours          SMALLINT NOT NULL DEFAULT 8,
    required_count          SMALLINT NOT NULL CHECK (required_count >= 1),       -- 每班最低在岗人数
    min_senior_count        SMALLINT NOT NULL DEFAULT 1,                         -- 每班最低 N2+ 骨干人数
    min_total_capability    NUMERIC(5,2) NOT NULL DEFAULT 6.0,                   -- 每班综合能力总分下限
    workload_weight         NUMERIC(3,2) NOT NULL DEFAULT 1.0,                   -- 负荷强度系数(D:1.3, E:1.1, N:1.5)
    UNIQUE (dept_id, shift_code)
);

-- ----------------------------------------------------------------------------
-- 5. 护士个人忌避/休假偏好表 (nurse_unavailabilities)
-- ----------------------------------------------------------------------------
CREATE TABLE nurse_unavailabilities (
    id                  BIGSERIAL PRIMARY KEY,
    nurse_id            BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_date         DATE NOT NULL,
    shift_code          VARCHAR(8) CHECK (shift_code IN ('ALL', 'D', 'E', 'N')),
    reason_type         VARCHAR(24) NOT NULL CHECK (reason_type IN ('ANNUAL_LEAVE', 'SICK_LEAVE', 'FAMILY_EVENT', 'TRAINING', 'PREFERENCE')),
    is_hard_constraint  BOOLEAN NOT NULL DEFAULT TRUE,            -- TRUE=不可排班，FALSE=尽量避让
    approved_by         BIGINT REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (nurse_id, target_date, shift_code)
);

-- ----------------------------------------------------------------------------
-- 6. 排班周期计划表 (schedule_plans)
-- ----------------------------------------------------------------------------
CREATE TABLE schedule_plans (
    id                  BIGSERIAL PRIMARY KEY,
    dept_id             BIGINT NOT NULL REFERENCES departments(id),
    plan_name           VARCHAR(100) NOT NULL,                    -- 如 "2027年1月内科病区排班表"
    start_date          DATE NOT NULL,
    end_date            DATE NOT NULL,
    status              VARCHAR(20) NOT NULL DEFAULT 'DRAFT'
                        CHECK (status IN ('DRAFT', 'AUDITED', 'PUBLISHED', 'ARCHIVED')),
    dept_version_hash   VARCHAR(64) NOT NULL,                     -- 当前排班快照指纹，用于防并发方案过期
    last_audit_score    NUMERIC(5,2),                             -- 最近一次人性化审查总分 (0-100)
    last_audit_passed   BOOLEAN DEFAULT FALSE,                    -- 硬约束是否全部通过
    created_by          BIGINT NOT NULL REFERENCES users(id),
    published_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (end_date >= start_date)
);

-- ----------------------------------------------------------------------------
-- 7. 排班槽位明细表 (schedule_slots) - 核心并发防线
-- ----------------------------------------------------------------------------
CREATE TABLE schedule_slots (
    id                  BIGSERIAL PRIMARY KEY,
    plan_id             BIGINT NOT NULL REFERENCES schedule_plans(id) ON DELETE CASCADE,
    dept_id             BIGINT NOT NULL REFERENCES departments(id),
    nurse_id            BIGINT NOT NULL REFERENCES users(id),
    shift_date          DATE NOT NULL,
    shift_code          VARCHAR(8) NOT NULL CHECK (shift_code IN ('D', 'E', 'N')),
    time_range          TSTZRANGE NOT NULL,                       -- 精确起止时间戳区间，用于物理防重叠
    status              VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'
                        CHECK (status IN ('ACTIVE', 'REST_APPROVED', 'CANCELLED')),
    is_locked           BOOLEAN NOT NULL DEFAULT FALSE,           -- 护士长手工锁定，重排引擎不可改动
    source_type         VARCHAR(24) NOT NULL DEFAULT 'AUTO'
                        CHECK (source_type IN ('AUTO', 'MANUAL', 'URGENT_COVER', 'MAKEUP_SHIFT')),
    related_swap_id     BIGINT,                                   -- 若为顶班或补班生成，关联应急调班单
    version             INT NOT NULL DEFAULT 1,                   -- 乐观锁版本号
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 【数据库物理级防线】同一护士在同一时间区间内绝对不允许存在两条 ACTIVE 班次
    CONSTRAINT no_overlap_nurse_active_shift
        EXCLUDE USING gist (
            nurse_id WITH =,
            time_range WITH &&
        ) WHERE (status = 'ACTIVE')
);

CREATE INDEX idx_slots_dept_date ON schedule_slots(dept_id, shift_date, status);
CREATE INDEX idx_slots_nurse_date ON schedule_slots(nurse_id, shift_date, status);

-- ----------------------------------------------------------------------------
-- 8. 应急请假与智能调班申请表 (swap_requests)
-- ----------------------------------------------------------------------------
CREATE TABLE swap_requests (
    id                  BIGSERIAL PRIMARY KEY,
    idempotency_key     VARCHAR(64) NOT NULL UNIQUE,              -- 前端生成幂等键，防重复提交
    dept_id             BIGINT NOT NULL REFERENCES departments(id),
    applicant_id        BIGINT NOT NULL REFERENCES users(id),
    target_slot_id      BIGINT NOT NULL REFERENCES schedule_slots(id),
    urgency_level       VARCHAR(16) NOT NULL DEFAULT 'NORMAL'
                        CHECK (urgency_level IN ('NORMAL', 'URGENT')), -- 距开班<=2h为URGENT
    reason              TEXT NOT NULL,
    status              VARCHAR(24) NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN (
                            'PENDING',           -- 已提交，等待预计算
                            'CALCULATED',        -- 已生成Top-N候选方案，待护士长审批
                            'NO_SOLUTION',       -- 科室内部硬约束无解，待破例或跨科支援
                            'APPROVED',          -- 护士长已同意并生效
                            'REJECTED',          -- 护士长驳回
                            'CANCELLED',         -- 申请人撤销
                            'EXPIRED'            -- 过期未处理
                        )),
    snapshot_hash       VARCHAR(64),                              -- 预计算时依赖的排班快照哈希
    candidate_plans     JSONB,                                    -- 预计算的 Top-N 顶班+补班方案详情
    selected_plan_idx   SMALLINT,                                 -- 护士长选中的方案序号
    reviewer_id         BIGINT REFERENCES users(id),
    review_comment      TEXT,
    reviewed_at         TIMESTAMPTZ,
    version             INT NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_swap_dept_status ON swap_requests(dept_id, status, created_at DESC);

-- ----------------------------------------------------------------------------
-- 9. 护士工时与补班/顶班复式账本 (nurse_work_ledger)
-- ----------------------------------------------------------------------------
CREATE TABLE nurse_work_ledger (
    id                  BIGSERIAL PRIMARY KEY,
    dept_id             BIGINT NOT NULL REFERENCES departments(id),
    nurse_id            BIGINT NOT NULL REFERENCES users(id),
    change_hours        NUMERIC(5,2) NOT NULL,                    -- +8.0 顶班/补班, -8.0 应急请假欠班
    entry_type          VARCHAR(24) NOT NULL CHECK (entry_type IN (
                            'EMERGENCY_LEAVE_DEBT',   -- 临时请假产生的待补工时 (-8)
                            'AUTO_MAKEUP_CREDIT',     -- 系统安排补班抵扣 (+8)
                            'URGENT_COVER_CREDIT',    -- 临时顶班贡献 (+8)
                            'COMP_OFF_USED',          -- 调休抵扣 (-8)
                            'MANUAL_ADJUST'           -- 护士长人工核销
                        )),
    related_swap_id     BIGINT REFERENCES swap_requests(id),
    related_slot_id     BIGINT REFERENCES schedule_slots(id),
    remark              VARCHAR(255),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_ledger_nurse ON nurse_work_ledger(nurse_id, created_at DESC);

-- ----------------------------------------------------------------------------
-- 10. 排班有效性及人性化审查报告表 (audit_reports)
-- ----------------------------------------------------------------------------
CREATE TABLE audit_reports (
    id                  BIGSERIAL PRIMARY KEY,
    plan_id             BIGINT NOT NULL REFERENCES schedule_plans(id) ON DELETE CASCADE,
    dept_id             BIGINT NOT NULL REFERENCES departments(id),
    is_valid            BOOLEAN NOT NULL,                         -- 硬约束是否 100% 合法
    hard_violation_cnt  INT NOT NULL DEFAULT 0,
    humanity_score      NUMERIC(5,2) NOT NULL,                    -- 0~100 人性化总分
    grade               VARCHAR(8) NOT NULL CHECK (grade IN ('S', 'A', 'B', 'C', 'FAIL')),
    dimension_scores    JSONB NOT NULL,                           -- 六大维度细分得分
    violations          JSONB NOT NULL DEFAULT '[]'::jsonb,       -- 违规与风险明细列表
    nurse_wellbeing     JSONB NOT NULL DEFAULT '[]'::jsonb,       -- 逐人关怀体检表
    suggestions         JSONB NOT NULL DEFAULT '[]'::jsonb,       -- 智能优化建议
    triggered_by        BIGINT REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ----------------------------------------------------------------------------
-- 11. 本地消息表 / 可靠通知队列 (outbox_notifications) - Transactional Outbox
-- ----------------------------------------------------------------------------
CREATE TABLE outbox_notifications (
    id                  BIGSERIAL PRIMARY KEY,
    recipient_id        BIGINT NOT NULL REFERENCES users(id),
    channel             VARCHAR(24) NOT NULL CHECK (channel IN ('WEBSOCKET', 'SMS', 'WECOM', 'VOICE_CALL')),
    event_type          VARCHAR(40) NOT NULL,                     -- SWAP_REQUESTED / SWAP_APPROVED / COVER_ASSIGNED / MAKEUP_SCHEDULED
    title               VARCHAR(128) NOT NULL,
    payload             JSONB NOT NULL,
    delivery_status     VARCHAR(16) NOT NULL DEFAULT 'PENDING'
                        CHECK (delivery_status IN ('PENDING', 'SENT', 'ACKED', 'FAILED')),
    retry_count         SMALLINT NOT NULL DEFAULT 0,
    acked_at            TIMESTAMPTZ,                              -- 顶班护士点击“已知晓/确认”时间戳
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    next_retry_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_outbox_pending ON outbox_notifications(delivery_status, next_retry_at);

-- ----------------------------------------------------------------------------
-- 12. 排班变更审计日志 (schedule_audit_logs)
-- ----------------------------------------------------------------------------
CREATE TABLE schedule_audit_logs (
    id                  BIGSERIAL PRIMARY KEY,
    dept_id             BIGINT NOT NULL REFERENCES departments(id),
    actor_id            BIGINT NOT NULL REFERENCES users(id),
    action              VARCHAR(48) NOT NULL,                     -- GENERATE_PLAN / LOCK_SLOT / APPROVE_SWAP / UPDATE_PROFILE
    target_type         VARCHAR(32) NOT NULL,
    target_id           BIGINT,
    before_state        JSONB,
    after_state         JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
