# 核心 API 接口规范、RBAC 权限矩阵与并发状态机

## 1. 认证与双角色权限控制（RBAC + 数据脱敏）

所有接口使用 JWT Bearer Token 认证，Payload 携带 `user_id`、`role`（`NURSE` / `HEAD_NURSE` / `DIRECTOR`）、`dept_id`。

### 强制安全隔离守则
1. **水平越权拦截**：普通护士访问 `/api/v1/my/*` 接口时，后端强制从 JWT 提取 `user_id` 过滤，**绝不信任前端传入的 `nurse_id` 参数**。
2. **垂直越权拦截**：所有 `/api/v1/manage/*` 接口绑定 `@require_role("HEAD_NURSE", "DIRECTOR")` 守卫，普通护士请求直接返回 `403 Forbidden`。
3. **敏感字段剥离**：普通护士端响应模型（DTO）中**物理移除** `age`、`emergency_skill`、`workload_capacity`、`head_nurse_notes` 等画像打分字段，防止抓包泄露。

---

## 2. 核心 RESTful & WebSocket 接口清单

### 2.1 认证与当前用户信息
| 方法 | 路径 | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/login` | 公开 | 工号+密码登录，签发 JWT 及角色菜单 |
| `GET` | `/api/v1/auth/me` | 登录 | 获取本人基础信息（普通护士不含敏感能力评分） |

### 2.2 普通护士端接口（仅限本人数据）
| 方法 | 路径 | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/my/schedule?start=YYYY-MM-DD&end=YYYY-MM-DD` | `NURSE` / 全体 | 查询**本人**排班日历（白/小夜/大夜/休息及顶班/补班标识） |
| `GET` | `/api/v1/my/ledger` | `NURSE` / 全体 | 查询**本人**工时汇总、欠班/待补班 hours、顶班贡献记录 |
| `GET` | `/api/v1/my/notifications` | `NURSE` / 全体 | 获取发给本人的通知（审批结果、顶班任务、补班安排） |
| `POST` | `/api/v1/my/notifications/{id}/ack` | `NURSE` / 全体 | 确认收到调班/顶班通知（更新 `acked_at`） |
| `POST` | `/api/v1/my/swap-requests` | `NURSE` | **班前报备突发请假/调班**（需携带 `Idempotency-Key` 请求头；自动校验距开班时间并异步触发 Top-N 方案预计算 + 通知护士长） |
| `GET` | `/api/v1/my/swap-requests` | `NURSE` | 查看本人提交的请假/调班申请状态及最终安排的补班时间段 |
| `POST` | `/api/v1/my/swap-requests/{id}/cancel` | `NURSE` | 在护士长未审批前撤销申请 |

### 2.3 护士长管理端：人员档案与能力画像
| 方法 | 路径 | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/manage/nurses` | `HEAD_NURSE` / `DIRECTOR` | 获取全科护士完整档案（含年龄、N0-N4层级、办事能力评分、孕期/哺乳期/免夜班/康复标签、近期顶班疲劳度） |
| `POST` | `/api/v1/manage/nurses` | `HEAD_NURSE` | 新增护士与初始画像 |
| `PUT` | `/api/v1/manage/nurses/{id}/profile` | `HEAD_NURSE` | **动态标记/调整**护士年龄、层级、四维办事能力、特殊关怀状态与私密备注 |
| `POST` | `/api/v1/manage/nurses/{id}/unavailability` | `HEAD_NURSE` | 录入休假、进修、家庭特殊忌避日期 |

### 2.4 护士长管理端：智能排班与双维审查
| 方法 | 路径 | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/manage/plans` | `HEAD_NURSE` / `DIRECTOR` | 获取科室排班计划列表 |
| `POST` | `/api/v1/manage/plans/generate` | `HEAD_NURSE` | **触发 OR-Tools 智能排班**（输入起止日期、科室规则，自动结合年龄/能力/上2休2生成最优草稿） |
| `GET` | `/api/v1/manage/plans/{plan_id}` | `HEAD_NURSE` / `DIRECTOR` | 获取全科排班矩阵（日期 $\times$ 护士/班次） |
| `PATCH` | `/api/v1/manage/slots/{slot_id}` | `HEAD_NURSE` | 护士长手工微调单个班次或锁定/解锁槽位（附带乐观锁 `version` 校验 + 即时 7 天滑窗冲突检测） |
| `POST` | `/api/v1/manage/plans/{plan_id}/audit` | `HEAD_NURSE` / `DIRECTOR` | **运行有效性 + 人性化深度审查引擎**，返回硬违规清单、百分制人文得分、逐人关怀体检表与优化建议 |
| `POST` | `/api/v1/manage/plans/{plan_id}/publish` | `HEAD_NURSE` | 发布排班表（若存在未解除的硬违规，默认阻断发布；支持带理由特批）并推送给全体护士 |

### 2.5 护士长管理端：突发请假接警与智能调班审批
| 方法 | 路径 | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/manage/swap-requests?status=CALCULATED` | `HEAD_NURSE` | 获取待审批应急请假列表，每条自动附带 **Top-3 推荐顶班+补班方案**、扰动评分与健康影响评估 |
| `POST` | `/api/v1/manage/swap-requests/{id}/recalculate` | `HEAD_NURSE` | 当排班发生变更导致旧方案过期时，一键即时增量重算最新方案 |
| `POST` | `/api/v1/manage/swap-requests/{id}/approve` | `HEAD_NURSE` | **同意请假并原子化应用选定方案**（原护士转休息 + 顶班人排入 + 自动生成原护士未来补班槽位 + 写入工时账本 + 本地消息表推送通知） |
| `POST` | `/api/v1/manage/swap-requests/{id}/reject` | `HEAD_NURSE` | 驳回申请并附原因 |

### 2.6 实时推送通道
- `WS /ws/notifications?token={jwt}`：
  - 护士提交突发请假 $\to$ 毫秒级弹窗+声音提醒推送给对应科室护士长；
  - 护士长同意调班 $\to$ 实时推送给请假护士（告知休息获批+新补班时间）及顶班护士（要求点击确认）。

---

## 3. 突发请假与应急调班状态机

```mermaid
stateDiagram-v2
    [*] --> PENDING : 护士班前报备请假\n(校验Idempotency-Key与开班时间窗)
    PENDING --> CALCULATED : 动态重排引擎\n算出 Top-N 顶班+补班方案\n(附带snapshot_hash)
    PENDING --> NO_SOLUTION : 科室硬约束满载无解\n(触发黄/红灯告警)

    CALCULATED --> APPROVED : 护士长选定方案并同意\n(加分布式锁+校验快照版本+原子落库)
    CALCULATED --> CALCULATED : 审批时发现底层排班已变\n(快照失效 -> 触发增量重算)
    CALCULATED --> REJECTED : 护士长驳回
    CALCULATED --> CANCELLED : 护士主动撤销
    CALCULATED --> EXPIRED : 超过开班时间未审批

    NO_SOLUTION --> APPROVED : 护士长启用受控破例方案\n或跨科机动护士支援
    NO_SOLUTION --> REJECTED : 护士长驳回

    APPROVED --> [*] : 原护士休息 + 补班落位\n+ 顶班确认 + 工时账本记账
    REJECTED --> [*]
    CANCELLED --> [*]
    EXPIRED --> [*]
```

---

## 4. 并发审批与防冲突执行伪代码（关键路径）

审批生效是全系统并发风险最高的写路径，严格遵循 **“分布式锁 $\to$ 按序悲观锁 $\to$ 快照与滑窗二次校验 $\to$ 原子落库 + Outbox 通知”** 五步法：

```python
async def approve_swap_request(swap_id: int, selected_plan_idx: int, reviewer_id: int):
    # 1. 获取科室粒度分布式锁（生产使用 Redis Redisson；单机开发使用 asyncio/进程锁）
    async with acquire_dept_lock(dept_id, timeout=5.0):
        async with db.begin():
            # 2. 悲观锁锁定申请单，确保幂等（仅 CALCULATED / NO_SOLUTION 可审批）
            req = await db.get_for_update(SwapRequest, swap_id)
            if req.status not in ("CALCULATED", "NO_SOLUTION"):
                raise ConflictError("该申请已被处理或状态已变更")

            chosen_plan = req.candidate_plans[selected_plan_idx]
            involved_nurse_ids = sorted(chosen_plan["involved_nurse_ids"])

            # 3. 【防死锁关键】按 nurse_id 严格升序锁定相关护士 7 天滑窗内的所有排班槽位
            slots = await db.lock_slots_by_nurses_ordered(
                dept_id=req.dept_id,
                nurse_ids=involved_nurse_ids,
                window_start=chosen_plan["window_start"],
                window_end=chosen_plan["window_end"],
            )

            # 4. 校验排班快照版本号 + 二次硬约束验证（防止审批延迟导致方案过期）
            current_hash = compute_dept_snapshot_hash(req.dept_id)
            if current_hash != req.snapshot_hash:
                if not revalidate_plan_hard_constraints(chosen_plan, slots):
                    raise SnapshotStaleError("底层排班已变动，该方案会产生冲突，请刷新最新方案")

            # 5. 原子化执行变更（原班次置为 REST_APPROVED，写入顶班槽位与补班槽位，记工时账本）
            apply_plan_mutations(db, req, chosen_plan)
            req.status = "APPROVED"
            req.selected_plan_idx = selected_plan_idx
            req.reviewer_id = reviewer_id
            req.reviewed_at = now_utc()

            # 6. 同事务写入本地消息表（Transactional Outbox），保证通知不丢
            enqueue_outbox_notifications(db, req, chosen_plan)
            # 更新科室排班快照哈希，使其他并发过期方案立即感知
            bump_dept_snapshot_hash(db, req.dept_id)
```
