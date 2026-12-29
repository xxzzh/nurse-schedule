# 护士智能排班与应急调班系统 (Nurse Schedule AI)

面向医院临床科室（核心服务对象为**护士长**，兼顾**普通护士**与**护理部领导**）的智能排班、突发请假应急重排与**有效性 + 人性化双维审查**全栈系统。

---

## 核心功能亮点

1. **三班倒（8h × 3）+ 上2休2 智能求解器（Google OR-Tools CP-SAT）**
   - 白班（08:00-16:00）、小夜班（16:00-24:00）、大夜班（00:00-08:00）；
   - 严格硬约束：每班在岗人数、N2+骨干兜底、单班综合能力总分、N0规培强制带教、最小 16 小时休息间隔（杜绝“反倒班/回马枪”）、连续工作 $\le 2$ 天、孕期/哺乳期/免大夜/康复期硬保护；
   - 软目标优化：强力抑制“碎班（0-1-0）”与“碎休（1-0-1）”、鼓励连续两天同班种（白白/小夜小夜/大夜大夜）、均衡夜班与周末、关怀 45 岁以上高龄护士。
2. **双维排班审查引擎（有效性硬核审查 + 百分制人性化体检）**
   - **有效性一票否决**：发现任意硬违规自动阻断发布并精准标红；
   - **六维人性化评分（S/A/B/C/FAIL）**：上2休2节律、夜班与工时公平、生物钟顺时针友好度、年龄与特殊人群关怀、能力搭配均衡、应急防过劳；
   - **逐人关怀体检表**：展示全科每位护士的总班数、夜班数、最长连班、碎班/碎休、个人疲劳指数与针对性关怀点评。
3. **突发请假与三层递进式智能调班闭环**
   - 护士班前报备请假 $\to$ 系统立即预计算 **Top-3 顶班+补班方案**（`L1 1对1精准互换` $\to$ `L2 CP-SAT链式最小扰动` $\to$ `L3 机动备班+工时账本` $\to$ `黄/红灯降级告警`） $\to$ WebSocket 强提醒护士长 $\to$ 护士长一键审批原子生效；
   - 内置**科室级锁 + 乐观锁版本控制 + 排班快照指纹校验 + 幂等键 + Transactional Outbox 本地消息表**，杜绝并发双批、重复顶班与漏通知。
4. **严格双角色权限隔离（RBAC + 数据脱敏）**
   - **普通护士端**：仅见本人排班、本人工时账本、本人请假与补班进度、顶班确认通知，物理剥离他人能力评分与护士长私密备注；
   - **护士长工作台**：全科排班大盘（含点击微调与锁定）、双维审查室、突发请假审批中心、全员年龄/能力/特殊情况动态标记档案库。

---

## 本地一键启动指南

### 1. 启动后端（FastAPI + OR-Tools CP-SAT）

```powershell
cd F:\antigravity\zhinengpaiban\backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload
```

- 首次启动会自动初始化 SQLite 数据库并生成“心内科一病区（18名模拟护士）”的 14 天已审查排班表；
- 如需切换生产级 PostgreSQL，参考 [docs/02-database-schema.sql](docs/02-database-schema.sql) 并设置环境变量 `DATABASE_URL`。
- 运行全部自动化测试（算法 + 审查 + RBAC + 并发/幂等 E2E）：
  ```powershell
  cd F:\antigravity\zhinengpaiban\backend
  .\.venv\Scripts\pytest.exe -v
  ```

### 2. 启动前端（React + TypeScript + Vite）

```powershell
cd F:\antigravity\zhinengpaiban\frontend
npm run dev
```

打开浏览器访问 `http://localhost:5173`，登录页已内置一键切换体验账号：
- **护士长（核心管理工作台）**：`HN001` / `admin123`（林秀芳）
- **护理部领导（督导视图）**：`DIR001` / `admin123`（郭明慧）
- **普通护士（个人端）**：`N009` / `nurse123`（李雪，青年骨干）、`N002`（47岁高龄骨干）、`N010`（孕期保护）、`N012`（机动备班）、`N018`（N0规培新人）

---

## 生产环境一键部署（Docker Compose）

在已安装 Docker 的医院内网服务器或云主机上，4 步即可拉起完整生产集群（PostgreSQL 16 + FastAPI/OR-Tools + Nginx）：

```bash
git clone https://github.com/xxzzh/nurse-schedule.git
cd nurse-schedule
cp .env.example .env   # 修改数据库密码与 JWT_SECRET
docker compose up -d --build
```

详细运维、HTTPS 接入与数据库定时备份命令见：[生产环境一键部署与运维手册](docs/05-production-deployment.md)。

---

## 设计与技术文档索引

1. [真实医院排班场景与业务深度研讨](docs/01-real-world-analysis.md)
2. [PostgreSQL 生产级数据库建表 DDL](docs/02-database-schema.sql)
3. [核心 API 接口规范、权限矩阵与并发状态机](docs/03-api-and-statemachine.md)
4. [排班有效性及人性化深度审查规范](docs/04-audit-and-humanity-spec.md)
5. [生产环境一键部署与运维手册 (Docker Compose)](docs/05-production-deployment.md)
