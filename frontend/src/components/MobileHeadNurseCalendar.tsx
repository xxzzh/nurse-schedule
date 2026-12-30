import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowLeftRight,
  BarChart3,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ClipboardCheck,
  Download,
  Edit3,
  HeartHandshake,
  Lock,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Users,
  Volume2,
  X,
} from 'lucide-react';
import { apiDownloadFile, apiFetch } from '../api';
import {
  AuditReport,
  GovernanceOverview,
  ManageSwapRequestItem,
  MutualSwapDryRunResult,
  MutualSwapRecommendation,
  NurseProfileManageItem,
  PlanDetailResponse,
  PlanSlotManage,
  SchedulePlanSummary,
  UserSafeInfo,
} from '../types';
import { speakPrivacySafeAlert } from '../utils/voiceAlert';
import { CalendarRangePicker } from './CalendarRangePicker';

interface Props {
  user: UserSafeInfo;
  onToast: (msg: string) => void;
  wsTick: number;
}

const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六'];
const SHIFT_META: { code: 'D' | 'E' | 'N'; name: string; hours: string }[] = [
  { code: 'D', name: '白班', hours: '08:00-16:00' },
  { code: 'E', name: '小夜班', hours: '16:00-24:00' },
  { code: 'N', name: '大夜班', hours: '00:00-08:00' },
];

function fmtDate(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function buildMonthGrid(year: number, monthIdx: number): { iso: string; day: number; inMonth: boolean }[] {
  const first = new Date(year, monthIdx, 1);
  const startDow = first.getDay();
  const start = new Date(year, monthIdx, 1 - startDow);
  const cells: { iso: string; day: number; inMonth: boolean }[] = [];
  for (let i = 0; i < 42; i++) {
    const cur = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
    cells.push({
      iso: fmtDate(cur),
      day: cur.getDate(),
      inMonth: cur.getMonth() === monthIdx,
    });
  }
  return cells;
}

export const MobileHeadNurseCalendar: React.FC<Props> = ({ user, onToast, wsTick }) => {
  const isDirector = user.role === 'DIRECTOR';
  const todayIso = useMemo(() => fmtDate(new Date()), []);
  const [viewMonth, setViewMonth] = useState(() => {
    const now = new Date();
    return { year: now.getFullYear(), month: now.getMonth() };
  });
  const [selectedDate, setSelectedDate] = useState<string>(todayIso);

  const [nurses, setNurses] = useState<NurseProfileManageItem[]>([]);
  const [planDetail, setPlanDetail] = useState<PlanDetailResponse | null>(null);
  const [swaps, setSwaps] = useState<ManageSwapRequestItem[]>([]);
  const [governance, setGovernance] = useState<GovernanceOverview | null>(null);
  const [chosenPlanIdx, setChosenPlanIdx] = useState<Record<number, number>>({});
  const [busy, setBusy] = useState(false);

  // Slide-up drawers inside the phone frame
  const [drawer, setDrawer] = useState<'none' | 'audit' | 'nurses' | 'generate' | 'governance' | 'mutual'>('none');
  const [mutualIds, setMutualIds] = useState<number[]>([]);
  const [mutualPairs, setMutualPairs] = useState<number[][] | null>(null);
  const [mutualRecs, setMutualRecs] = useState<MutualSwapRecommendation[]>([]);
  const [mutualPreview, setMutualPreview] = useState<MutualSwapDryRunResult | null>(null);
  const [editNurse, setEditNurse] = useState<NurseProfileManageItem | null>(null);
  const [editSlot, setEditSlot] = useState<PlanSlotManage | null>(null);
  const [slotNurseId, setSlotNurseId] = useState<number>(0);
  const [slotLocked, setSlotLocked] = useState<boolean>(false);
  const [genStart, setGenStart] = useState<string>(() => fmtDate(new Date()));
  const [genEnd, setGenEnd] = useState<string>(() => {
    const d = new Date();
    d.setDate(d.getDate() + 15);
    return fmtDate(d);
  });

  const loadAll = useCallback(async () => {
    const [nsR, psR, swR, govR] = await Promise.allSettled([
      apiFetch<NurseProfileManageItem[]>('/api/v1/manage/nurses'),
      apiFetch<SchedulePlanSummary[]>('/api/v1/manage/plans'),
      apiFetch<ManageSwapRequestItem[]>('/api/v1/manage/swap-requests'),
      apiFetch<GovernanceOverview>('/api/v1/manage/governance'),
    ]);
    if (nsR.status === 'fulfilled') setNurses(nsR.value);
    if (swR.status === 'fulfilled') setSwaps(swR.value);
    if (govR.status === 'fulfilled') setGovernance(govR.value);
    if (psR.status === 'fulfilled' && psR.value.length > 0) {
      try {
        const detail = await apiFetch<PlanDetailResponse>(`/api/v1/manage/plans/${psR.value[0].id}`);
        setPlanDetail(detail);
      } catch (err) {
        onToast(err instanceof Error ? err.message : '加载排班明细失败');
      }
    }
  }, [onToast]);

  useEffect(() => {
    loadAll();
  }, [loadAll, wsTick]);

  const nurseMap = useMemo(() => new Map(nurses.map((n) => [n.user_id, n])), [nurses]);
  const pendingSwaps = useMemo(
    () => swaps.filter((s) => ['PENDING', 'CALCULATED', 'NO_SOLUTION'].includes(s.status)),
    [swaps],
  );
  const pendingByDate = useMemo(() => {
    const map = new Map<string, ManageSwapRequestItem[]>();
    for (const s of pendingSwaps) {
      if (!s.target_date) continue;
      const arr = map.get(s.target_date) || [];
      arr.push(s);
      map.set(s.target_date, arr);
    }
    return map;
  }, [pendingSwaps]);

  const slotsByDate = useMemo(() => {
    const map = new Map<string, PlanSlotManage[]>();
    if (!planDetail) return map;
    for (const s of planDetail.slots) {
      if (s.status !== 'ACTIVE') continue;
      const arr = map.get(s.shift_date) || [];
      arr.push(s);
      map.set(s.shift_date, arr);
    }
    return map;
  }, [planDetail]);

  const cells = useMemo(() => buildMonthGrid(viewMonth.year, viewMonth.month), [viewMonth]);
  const daySlots = slotsByDate.get(selectedDate) || [];
  const audit = planDetail?.latest_audit ?? null;

  const shiftMonth = (delta: number) => {
    const next = new Date(viewMonth.year, viewMonth.month + delta, 1);
    setViewMonth({ year: next.getFullYear(), month: next.getMonth() });
  };

  const handleApproveSwap = async (sw: ManageSwapRequestItem) => {
    setBusy(true);
    try {
      const idx = chosenPlanIdx[sw.id] ?? 0;
      const res = await apiFetch<{ post_audit_score: number }>(`/api/v1/manage/swap-requests/${sw.id}/approve`, {
        method: 'POST',
        body: JSON.stringify({ selected_plan_idx: idx, review_comment: 'App端护士长已一键审批并智能调班' }),
      });
      onToast(`审批生效！顶班与补班已落库，复审得分 ${res.post_audit_score}`);
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '审批失败');
    } finally {
      setBusy(false);
    }
  };

  const handleRecalcSwap = async (swapId: number) => {
    try {
      await apiFetch(`/api/v1/manage/swap-requests/${swapId}/recalculate`, { method: 'POST' });
      onToast('已按最新排班重算 Top-3 方案');
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '重算失败');
    }
  };

  const handleQuickGenerate = async () => {
    setBusy(true);
    try {
      const res = await apiFetch<{ message: string; audit: AuditReport }>('/api/v1/manage/plans/generate', {
        method: 'POST',
        body: JSON.stringify({
          plan_name: `App端智能排班 (${genStart.slice(5)}~${genEnd.slice(5)})`,
          start_date: genStart,
          end_date: genEnd,
          max_time_seconds: 5.0,
        }),
      });
      onToast(`${res.message} 人性化 ${res.audit.humanity_score}分(${res.audit.grade})`);
      setDrawer('none');
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '求解失败');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveSlot = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editSlot) return;
    try {
      const res = await apiFetch<{ audit: AuditReport }>(`/api/v1/manage/slots/${editSlot.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          nurse_id: slotNurseId,
          shift_code: editSlot.shift_code,
          is_locked: slotLocked,
          expected_version: editSlot.version,
        }),
      });
      onToast(res.audit.is_valid ? `微调完成，复审通过(${res.audit.humanity_score}分)` : `触发 ${res.audit.hard_violation_cnt} 项硬违规，请检查审查抽屉！`);
      setEditSlot(null);
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存失败');
    }
  };

  const handleSaveNurse = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editNurse) return;
    try {
      await apiFetch(`/api/v1/manage/nurses/${editNurse.user_id}/profile`, {
        method: 'PUT',
        body: JSON.stringify({
          age: editNurse.age,
          years_of_service: editNurse.years_of_service,
          nursing_level: editNurse.nursing_level,
          emergency_skill: editNurse.emergency_skill,
          workload_capacity: editNurse.workload_capacity,
          communication_skill: editNurse.communication_skill,
          can_mentor: editNurse.can_mentor,
          is_pregnant: editNurse.is_pregnant,
          is_lactating: editNurse.is_lactating,
          no_night_shift: editNurse.no_night_shift,
          is_recovery: editNurse.is_recovery,
          recovery_until: editNurse.recovery_until || null,
          is_float_pool: editNurse.is_float_pool,
          commute_minutes: editNurse.commute_minutes,
          head_nurse_notes: editNurse.head_nurse_notes,
        }),
      });
      onToast(`已更新 ${editNurse.full_name} 的能力/年龄画像`);
      setEditNurse(null);
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存画像失败');
    }
  };

  return (
    <div className="m-body">
      {/* Top Status Capsule: Audit Grade & Pending Swap Alert */}
      <div className="m-kpi-strip">
        <button
          type="button"
          className="m-audit-pill"
          onClick={() => setDrawer('audit')}
        >
          <HeartHandshake size={14} />
          <span>审查：{audit ? `${audit.humanity_score}分 · ${audit.grade}级` : '未审查'}</span>
          <span className={`tag ${audit?.is_valid ? 'tag-ok' : 'tag-err'}`} style={{ margin: 0 }}>
            {audit?.is_valid ? '有效' : '有违规'}
          </span>
        </button>

        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {isDirector && <span className="tag tag-float" style={{ margin: 0 }}>督导只读</span>}
          <button className="btn btn-sm" style={{ padding: '5px 8px' }} onClick={loadAll}>
            <RefreshCw size={13} />
          </button>
        </div>
      </div>

      {/* Head Nurse / Director Month Calendar */}
      <div className="m-card">
        <div className="m-cal-header">
          <button className="m-icon-btn" onClick={() => shiftMonth(-1)}><ChevronLeft size={16} /></button>
          <strong>{viewMonth.year}年 {viewMonth.month + 1}月 · 科室排班日历</strong>
          <button className="m-icon-btn" onClick={() => shiftMonth(1)}><ChevronRight size={16} /></button>
        </div>

        <div className="m-cal-weekdays">
          {WEEKDAYS.map((w) => <div key={w}>{w}</div>)}
        </div>

        <div className="m-cal-grid">
          {cells.map((c) => {
            const list = slotsByDate.get(c.iso) || [];
            const dCnt = list.filter((s) => s.shift_code === 'D').length;
            const eCnt = list.filter((s) => s.shift_code === 'E').length;
            const nCnt = list.filter((s) => s.shift_code === 'N').length;
            const hasSlots = list.length > 0;
            const pendingCnt = (pendingByDate.get(c.iso) || []).length;
            const isSel = c.iso === selectedDate;

            return (
              <button
                key={c.iso}
                type="button"
                className={`m-cal-cell ${c.inMonth ? '' : 'muted'} ${isSel ? 'selected' : ''} ${c.iso === todayIso ? 'today' : ''}`}
                onClick={() => setSelectedDate(c.iso)}
              >
                <span className="m-cal-day">{c.day}</span>
                {pendingCnt > 0 && <span className="m-cal-alert-dot">{pendingCnt}</span>}
                {hasSlots ? (
                  <div className="m-cal-dots">
                    <span className="dot-d" title={`白${dCnt}`}>{dCnt}</span>
                    <span className="dot-e" title={`小${eCnt}`}>{eCnt}</span>
                    <span className="dot-n" title={`大${nCnt}`}>{nCnt}</span>
                  </div>
                ) : (
                  <span className="m-cal-rest">-</span>
                )}
              </button>
            );
          })}
        </div>
        <div style={{ fontSize: 10, color: '#64748b', marginTop: 6, display: 'flex', justifyContent: 'space-between' }}>
          <span>格内三色数 = 白/小夜/大夜在岗数</span>
          <span style={{ color: '#dc2626' }}>● 红标 = 当日有待审突发请假</span>
        </div>
      </div>

      {/* Selected Date 3-Shift Roster Card */}
      <div className="m-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <strong style={{ fontSize: 14 }}>{selectedDate} 三班在岗明细</strong>
          {!isDirector && <span style={{ fontSize: 11, color: '#64748b' }}>点姓名可换人/锁定</span>}
        </div>
        {daySlots.length === 0 ? (
          <div style={{ fontSize: 12, color: '#64748b' }}>该日期暂无排班数据（点击日历中标有数字的日期查看）。</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {SHIFT_META.map((m) => {
              const team = daySlots.filter((s) => s.shift_code === m.code);
              return (
                <div key={m.code} style={{ background: '#f8fafc', borderRadius: 8, padding: '8px 10px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 6 }}>
                    <span className={`shift-pill shift-${m.code}`}>{m.name} ({team.length}人)</span>
                    <span style={{ color: '#64748b' }}>{m.hours}</span>
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {team.map((sl) => {
                      const info = nurseMap.get(sl.nurse_id);
                      return (
                        <button
                          key={sl.id}
                          type="button"
                          className="m-nurse-chip"
                          onClick={() => {
                            if (isDirector) return;
                            setEditSlot(sl);
                            setSlotNurseId(sl.nurse_id);
                            setSlotLocked(sl.is_locked);
                          }}
                        >
                          <span>{sl.nurse_name}</span>
                          {info && <span style={{ color: '#64748b', fontSize: 10 }}>{info.nursing_level}</span>}
                          {sl.is_locked && <Lock size={10} color="#0f766e" />}
                          {sl.source_type === 'URGENT_COVER' && <span style={{ color: '#1d4ed8', fontSize: 10 }}>顶</span>}
                          {sl.source_type === 'MAKEUP_SHIFT' && <span style={{ color: '#b45309', fontSize: 10 }}>补</span>}
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Pending Emergency Leave Approval Cards (Always surfaced clearly) */}
      <div className="m-card" style={{ borderLeft: pendingSwaps.length > 0 ? '3px solid #dc2626' : '3px solid #0f766e' }}>
        <div className="m-section-title" style={{ color: pendingSwaps.length > 0 ? '#dc2626' : '#0f766e' }}>
          <ShieldAlert size={14} /> 突发请假智能调班审批 ({pendingSwaps.length})
        </div>
        {pendingSwaps.length === 0 ? (
          <div style={{ fontSize: 12, color: '#64748b' }}>当前无待审批突发请假。可切换右侧普通护士身份发起请假测试。</div>
        ) : (
          pendingSwaps.map((sw) => {
            const selIdx = chosenPlanIdx[sw.id] ?? 0;
            return (
              <div key={sw.id} style={{ border: '1px solid #fecaca', background: '#fff5f5', borderRadius: 10, padding: 10, marginBottom: 8 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 13 }}>
                  <strong>{sw.applicant_name} · {sw.target_date} {sw.target_shift_name}</strong>
                  <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
                    <button
                      type="button"
                      className="m-icon-btn"
                      title="播报隐私安全语音（不念事由）"
                      onClick={() => {
                        const txt = sw.voice_text || `${sw.applicant_name}${sw.target_date}${sw.target_shift_name}请假，请查收。`;
                        speakPrivacySafeAlert(txt, true);
                        onToast(`语音播报：「${txt}」`);
                      }}
                    >
                      <Volume2 size={13} color="#0f766e" />
                    </button>
                    {sw.urgency_level === 'URGENT' && <span className="tag tag-err" style={{ margin: 0 }}>紧急</span>}
                  </div>
                </div>
                <div style={{ fontSize: 12, color: '#475569', margin: '4px 0 8px' }}>事由：{sw.reason}</div>

                {/* Compact Top-3 Plan Selector */}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 8 }}>
                  {sw.candidate_plans.map((p) => (
                    <div
                      key={p.plan_index}
                      onClick={() => setChosenPlanIdx((prev) => ({ ...prev, [sw.id]: p.plan_index }))}
                      style={{
                        border: `1.5px solid ${selIdx === p.plan_index ? '#0f766e' : '#e2e8f0'}`,
                        background: selIdx === p.plan_index ? '#f0fdfa' : '#fff',
                        borderRadius: 8,
                        padding: 8,
                        fontSize: 11,
                        cursor: 'pointer',
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontWeight: 700, marginBottom: 2 }}>
                        <span>方案{p.plan_index + 1}：{p.cover_nurse_name ? `${p.cover_nurse_name}顶班` : p.strategy_level}</span>
                        <span style={{ color: '#0f766e' }}>公平 {p.fairness_score}</span>
                      </div>
                      <div style={{ color: '#475569' }}>
                        {p.makeup_date ? `补班：${sw.applicant_name} 调至 ${p.makeup_date} ${p.makeup_shift}班（双人平账）` : p.summary}
                      </div>
                    </div>
                  ))}
                </div>

                {!isDirector && (
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button className="btn btn-sm" style={{ flex: 1, justifyContent: 'center' }} onClick={() => handleRecalcSwap(sw.id)}>
                      重算
                    </button>
                    <button className="btn btn-primary btn-sm" style={{ flex: 2, justifyContent: 'center' }} disabled={busy} onClick={() => handleApproveSwap(sw)}>
                      <CheckCircle2 size={13} /> 同意并自动调班
                    </button>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Compact Bottom Module Action Dock */}
      <div className="m-dock">
        {!isDirector && (
          <>
            <button className="m-dock-btn" onClick={() => { setMutualIds([]); setMutualPairs(null); setMutualRecs([]); setMutualPreview(null); setDrawer('mutual'); }}>
              <ArrowLeftRight size={15} />
              <span>协议换班</span>
            </button>
            <button className="m-dock-btn" onClick={() => setDrawer('generate')}>
              <Sparkles size={15} />
              <span>一键排班</span>
            </button>
          </>
        )}
        <button className="m-dock-btn" onClick={() => setDrawer('nurses')}>
          <Users size={15} />
          <span>18人画像</span>
        </button>
        <button className="m-dock-btn" onClick={() => setDrawer('audit')}>
          <ClipboardCheck size={15} />
          <span>审查体检</span>
        </button>
        <button className="m-dock-btn" onClick={() => setDrawer('governance')}>
          <BarChart3 size={15} />
          <span>督导日志</span>
        </button>
        <button
          className="m-dock-btn"
          onClick={async () => {
            if (!planDetail) return;
            try {
              await apiDownloadFile(
                `/api/v1/manage/plans/${planDetail.plan.id}/export-excel`,
                `${planDetail.plan.plan_name}_${planDetail.plan.start_date}.xlsx`,
              );
              onToast('已导出上墙 Excel 排班表！');
            } catch (err) {
              onToast(err instanceof Error ? err.message : '导出失败');
            }
          }}
        >
          <Download size={15} />
          <span>导出Excel</span>
        </button>
      </div>

      {/* ==================== DRAWER: MOBILE MUTUAL SWAP ==================== */}
      {drawer === 'mutual' && planDetail && (
        <div className="m-sheet-backdrop" onClick={() => setDrawer('none')}>
          <div className="m-sheet m-sheet-tall" onClick={(e) => e.stopPropagation()}>
            <div className="m-sheet-header">
              <strong>协议换班（2人互换 / 多人轮换）</strong>
              <button className="m-icon-btn" onClick={() => setDrawer('none')}><X size={16} /></button>
            </div>
            <p style={{ fontSize: 11, color: '#64748b', marginTop: 0 }}>
              选 2~5 位不同护士的班次，沙盒预检无冲突后原子互换并锁定，绝不打乱全科其他同事。
            </p>
            <div className="form-group">
              <select
                defaultValue=""
                onChange={async (e) => {
                  const sid = Number(e.target.value);
                  if (sid && !mutualIds.includes(sid)) {
                    const nextIds = [...mutualIds, sid];
                    setMutualIds(nextIds);
                    setMutualPairs(null);
                    setMutualPreview(null);
                    if (nextIds.length === 1) {
                      try {
                        const r = await apiFetch<{ recommendations: MutualSwapRecommendation[] }>(
                          `/api/v1/manage/plans/${planDetail.plan.id}/mutual-swap/recommend`,
                          { method: 'POST', body: JSON.stringify({ source_slot_id: sid, max_results: 4 }) },
                        );
                        setMutualRecs(r.recommendations);
                      } catch {
                        setMutualRecs([]);
                      }
                    }
                  }
                  e.target.value = '';
                }}
              >
                <option value="">-- 添加参与换班的班次 ({mutualIds.length}已选) --</option>
                {planDetail.slots.filter((s) => s.status === 'ACTIVE' && !mutualIds.includes(s.id)).map((s) => (
                  <option key={s.id} value={s.id}>{s.shift_date} · {s.shift_code} · {s.nurse_name}</option>
                ))}
              </select>
            </div>
            {mutualRecs.length > 0 && (
              <div style={{ marginBottom: 8, display: 'flex', flexDirection: 'column', gap: 5 }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: '#0f766e' }}>✨ 智能推荐不降分对调（点击一键选定）：</div>
                {mutualRecs.slice(0, 3).map((rec, idx) => (
                  <button
                    key={idx}
                    type="button"
                    className="btn btn-sm"
                    style={{ flexDirection: 'column', alignItems: 'flex-start', textAlign: 'left', padding: 7 }}
                    onClick={async () => {
                      const usePairs = rec.swap_pairs;
                      const useIds = usePairs ? [] : rec.slot_ids;
                      setMutualPairs(usePairs);
                      setMutualIds(useIds);
                      try {
                        const res = await apiFetch<MutualSwapDryRunResult>(`/api/v1/manage/plans/${planDetail.plan.id}/mutual-swap`, {
                          method: 'POST',
                          body: JSON.stringify({ slot_ids: useIds, swap_pairs: usePairs, dry_run: true }),
                        });
                        setMutualPreview(res);
                      } catch (err) {
                        onToast(err instanceof Error ? err.message : '预检失败');
                      }
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', width: '100%' }}>
                      <span className={`tag ${rec.swap_type === 'BLOCK_2DAY' ? 'tag-ok' : 'tag-float'}`} style={{ margin: 0, fontSize: 10 }}>{rec.badge}</span>
                      <strong style={{ color: '#15803d', fontSize: 11 }}>{rec.after_score}分({rec.after_grade})</strong>
                    </div>
                    <div style={{ fontSize: 11, marginTop: 2 }}>{rec.title}</div>
                  </button>
                ))}
              </div>
            )}
            {mutualIds.length > 0 && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: 8 }}>
                {mutualIds.map((sid, idx) => {
                  const s = planDetail.slots.find((it) => it.id === sid);
                  return s ? <span key={sid} className="tag tag-float">{idx + 1}. {s.nurse_name}({s.shift_date.slice(5)} {s.shift_code})</span> : null;
                })}
              </div>
            )}
            {mutualPreview && (
              <div style={{ fontSize: 11, padding: 8, borderRadius: 8, marginBottom: 10, background: mutualPreview.can_execute ? '#f0fdf4' : '#fef2f2', color: mutualPreview.can_execute ? '#15803d' : '#b91c1c' }}>
                {mutualPreview.can_execute
                  ? `✅ 预检通过！人性化得分 ${mutualPreview.before_score} → ${mutualPreview.after_score} (${mutualPreview.after_grade}级)`
                  : `❌ 冲突拦截：${mutualPreview.hard_errors?.join('；')}`}
              </div>
            )}
            <div style={{ display: 'flex', gap: 6 }}>
              <button
                type="button"
                className="btn btn-sm"
                style={{ flex: 1, justifyContent: 'center' }}
                disabled={!mutualPairs && mutualIds.length < 2}
                onClick={async () => {
                  try {
                    const res = await apiFetch<MutualSwapDryRunResult>(`/api/v1/manage/plans/${planDetail.plan.id}/mutual-swap`, {
                      method: 'POST',
                      body: JSON.stringify({ slot_ids: mutualPairs ? [] : mutualIds, swap_pairs: mutualPairs, dry_run: true }),
                    });
                    setMutualPreview(res);
                  } catch (err) {
                    onToast(err instanceof Error ? err.message : '预检失败');
                  }
                }}
              >
                沙盒预检
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ flex: 2, justifyContent: 'center' }}
                disabled={!mutualPreview?.can_execute}
                onClick={async () => {
                  try {
                    await apiFetch(`/api/v1/manage/plans/${planDetail.plan.id}/mutual-swap`, {
                      method: 'POST',
                      body: JSON.stringify({ slot_ids: mutualPairs ? [] : mutualIds, swap_pairs: mutualPairs, dry_run: false }),
                    });
                    onToast('协议换班已原子生效并自动锁定，已通知参与护士！');
                    setDrawer('none');
                    await loadAll();
                  } catch (err) {
                    onToast(err instanceof Error ? err.message : '执行失败');
                  }
                }}
              >
                确认原子互换
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ==================== DRAWER: AUDIT & WELLBEING ==================== */}
      {drawer === 'audit' && audit && (
        <div className="m-sheet-backdrop" onClick={() => setDrawer('none')}>
          <div className="m-sheet m-sheet-tall" onClick={(e) => e.stopPropagation()}>
            <div className="m-sheet-header">
              <strong>有效性 & 人性化审查报告 ({audit.humanity_score}分 · {audit.grade}级)</strong>
              <button className="m-icon-btn" onClick={() => setDrawer('none')}><X size={16} /></button>
            </div>
            <div style={{ marginBottom: 10 }}>
              <span className={`tag ${audit.is_valid ? 'tag-ok' : 'tag-err'}`}>
                {audit.is_valid ? '硬约束 0 违规（临床有效）' : `存在 ${audit.hard_violation_cnt} 项硬违规`}
              </span>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
              {audit.dimension_scores.map((d) => (
                <div key={d.key} style={{ fontSize: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 3 }}>
                    <span>{d.label}</span>
                    <strong>{d.score}/{d.max_score}</strong>
                  </div>
                  <div className="progress-track">
                    <div className="progress-fill" style={{ width: `${Math.round((d.score / d.max_score) * 100)}%` }} />
                  </div>
                </div>
              ))}
            </div>
            <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 6 }}>18 人逐人关怀体检</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {audit.nurse_wellbeing.map((w) => (
                <div key={w.nurse_id} style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 8, fontSize: 11 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <strong>{w.nurse_name} ({w.age}岁·{w.nursing_level})</strong>
                    <span>{w.total_shifts}班 · 大夜{w.night_shifts} · 疲劳{w.fatigue_index}</span>
                  </div>
                  <div style={{ color: '#475569', marginTop: 3 }}>{w.humanity_comment}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* ==================== DRAWER: 18 NURSES PROFILE MARKING ==================== */}
      {drawer === 'nurses' && (
        <div className="m-sheet-backdrop" onClick={() => setDrawer('none')}>
          <div className="m-sheet m-sheet-tall" onClick={(e) => e.stopPropagation()}>
            <div className="m-sheet-header">
              <strong>科室 18 名护士档案（年龄·能力·关怀）</strong>
              <button className="m-icon-btn" onClick={() => setDrawer('none')}><X size={16} /></button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {nurses.map((n) => (
                <div key={n.user_id} style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 9, fontSize: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <strong>{n.full_name}</strong> <span style={{ color: '#64748b' }}>{n.age}岁 · {n.nursing_level} · 能力{n.capability_score}</span>
                    </div>
                    {!isDirector && (
                      <button className="btn btn-sm" style={{ padding: '3px 7px', fontSize: 11 }} onClick={() => setEditNurse({ ...n })}>
                        <Edit3 size={11} /> 标记
                      </button>
                    )}
                  </div>
                  <div style={{ marginTop: 4 }}>
                    {n.care_tags.map((t) => <span key={t} className="tag tag-care">{t}</span>)}
                  </div>
                  {n.head_nurse_notes && <div style={{ fontSize: 11, color: '#64748b', marginTop: 3 }}>{n.head_nurse_notes}</div>}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* ==================== DRAWER: GOVERNANCE & AUDIT LOGS ==================== */}
      {drawer === 'governance' && governance && (
        <div className="m-sheet-backdrop" onClick={() => setDrawer('none')}>
          <div className="m-sheet m-sheet-tall" onClick={(e) => e.stopPropagation()}>
            <div className="m-sheet-header">
              <strong>护理部督导看板与审计日志</strong>
              <button className="m-icon-btn" onClick={() => setDrawer('none')}><X size={16} /></button>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 12 }}>
              <span className="tag tag-float">在册 {governance.total_nurses} 人</span>
              <span className="tag tag-ok">N2+骨干 {governance.senior_n2_plus_count} 人</span>
              <span className="tag tag-care">孕期 {governance.special_care_summary.pregnant} / 哺乳 {governance.special_care_summary.lactating}</span>
              <span className="tag tag-senior">45+高龄 {governance.special_care_summary.senior_age} 人</span>
            </div>
            <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 6 }}>最近排班审计记录</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {governance.audit_logs.map((lg) => (
                <div key={lg.id} style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 8, fontSize: 11 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <strong>{lg.actor_name} · {lg.action}</strong>
                    <span style={{ color: '#64748b' }}>{lg.created_at?.slice(5, 16).replace('T', ' ')}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* ==================== DRAWER: QUICK GENERATE ==================== */}
      {drawer === 'generate' && (
        <div className="m-sheet-backdrop" onClick={() => setDrawer('none')}>
          <div className="m-sheet m-sheet-tall" onClick={(e) => e.stopPropagation()}>
            <div className="m-sheet-header">
              <strong>OR-Tools 一键智能排班（日历点选周期）</strong>
              <button className="m-icon-btn" onClick={() => setDrawer('none')}><X size={16} /></button>
            </div>
            <CalendarRangePicker
              compact
              startDate={genStart}
              endDate={genEnd}
              onChange={(s, e) => {
                setGenStart(s);
                setGenEnd(e);
              }}
            />
            <button className="btn btn-primary" style={{ width: '100%', justifyContent: 'center' }} disabled={busy} onClick={handleQuickGenerate}>
              <Sparkles size={15} /> {busy ? 'CP-SAT 求解中...' : `开始智能排班 (${genStart.slice(5)}~${genEnd.slice(5)})`}
            </button>
          </div>
        </div>
      )}

      {/* ==================== SHEET: MANUAL SLOT EDIT ==================== */}
      {editSlot && (
        <div className="m-sheet-backdrop" onClick={() => setEditSlot(null)}>
          <div className="m-sheet" onClick={(e) => e.stopPropagation()}>
            <div className="m-sheet-header">
              <strong>微调班次 ({editSlot.shift_date} {editSlot.shift_code} · v{editSlot.version})</strong>
              <button className="m-icon-btn" onClick={() => setEditSlot(null)}><X size={16} /></button>
            </div>
            <form onSubmit={handleSaveSlot}>
              <div className="form-group">
                <label>指派护士</label>
                <select value={slotNurseId} onChange={(e) => setSlotNurseId(Number(e.target.value))}>
                  {nurses.map((n) => (
                    <option key={n.user_id} value={n.user_id}>{n.full_name} ({n.age}岁·{n.nursing_level})</option>
                  ))}
                </select>
              </div>
              <div className="form-group">
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input type="checkbox" checked={slotLocked} onChange={(e) => setSlotLocked(e.target.checked)} />
                  锁定该班次（重排引擎不可改动）
                </label>
              </div>
              <button type="submit" className="btn btn-primary" style={{ width: '100%', justifyContent: 'center' }}>
                保存并即时复审
              </button>
            </form>
          </div>
        </div>
      )}

      {/* ==================== SHEET: QUICK EDIT NURSE PROFILE ==================== */}
      {editNurse && (
        <div className="m-sheet-backdrop" onClick={() => setEditNurse(null)}>
          <div className="m-sheet m-sheet-tall" onClick={(e) => e.stopPropagation()}>
            <div className="m-sheet-header">
              <strong>标记画像：{editNurse.full_name}</strong>
              <button className="m-icon-btn" onClick={() => setEditNurse(null)}><X size={16} /></button>
            </div>
            <form onSubmit={handleSaveNurse}>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                <div className="form-group">
                  <label>年龄</label>
                  <input className="input" type="number" min={18} max={65} value={editNurse.age} onChange={(e) => setEditNurse({ ...editNurse, age: Number(e.target.value) })} />
                </div>
                <div className="form-group">
                  <label>层级</label>
                  <select value={editNurse.nursing_level} onChange={(e) => setEditNurse({ ...editNurse, nursing_level: e.target.value as NurseProfileManageItem['nursing_level'] })}>
                    <option value="N0">N0</option><option value="N1">N1</option><option value="N2">N2</option><option value="N3">N3</option><option value="N4">N4</option>
                  </select>
                </div>
              </div>
              <div className="form-group">
                <label>应急抢救({editNurse.emergency_skill}) / 操作抗压({editNurse.workload_capacity}) / 沟通({editNurse.communication_skill})</label>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 6 }}>
                  <input type="range" min={1} max={5} value={editNurse.emergency_skill} onChange={(e) => setEditNurse({ ...editNurse, emergency_skill: Number(e.target.value) })} />
                  <input type="range" min={1} max={5} value={editNurse.workload_capacity} onChange={(e) => setEditNurse({ ...editNurse, workload_capacity: Number(e.target.value) })} />
                  <input type="range" min={1} max={5} value={editNurse.communication_skill} onChange={(e) => setEditNurse({ ...editNurse, communication_skill: Number(e.target.value) })} />
                </div>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6, marginBottom: 10, fontSize: 12 }}>
                <label><input type="checkbox" checked={editNurse.is_pregnant} onChange={(e) => setEditNurse({ ...editNurse, is_pregnant: e.target.checked })} /> 孕期保护</label>
                <label><input type="checkbox" checked={editNurse.is_lactating} onChange={(e) => setEditNurse({ ...editNurse, is_lactating: e.target.checked })} /> 哺乳期</label>
                <label><input type="checkbox" checked={editNurse.no_night_shift} onChange={(e) => setEditNurse({ ...editNurse, no_night_shift: e.target.checked })} /> 免大夜班</label>
                <label><input type="checkbox" checked={editNurse.is_recovery} onChange={(e) => setEditNurse({ ...editNurse, is_recovery: e.target.checked })} /> 康复低负荷</label>
                <label><input type="checkbox" checked={editNurse.can_mentor} onChange={(e) => setEditNurse({ ...editNurse, can_mentor: e.target.checked })} /> 带教资格</label>
                <label><input type="checkbox" checked={editNurse.is_float_pool} onChange={(e) => setEditNurse({ ...editNurse, is_float_pool: e.target.checked })} /> 机动备班</label>
              </div>
              <button type="submit" className="btn btn-primary" style={{ width: '100%', justifyContent: 'center' }}>保存画像</button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
