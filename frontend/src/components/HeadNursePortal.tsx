import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeftRight,
  BarChart3,
  CalendarDays,
  CheckCircle2,
  ClipboardCheck,
  Download,
  Edit3,
  HeartHandshake,
  Lock,
  PhoneCall,
  Play,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Unlock,
  Users,
  Volume2,
} from 'lucide-react';
import { apiDownloadFile, apiFetch } from '../api';
import {
  AuditReport,
  DispatchLogItem,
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

const SHIFT_SHORT: Record<string, string> = { D: '白班', E: '小夜', N: '大夜' };

function buildDateList(startStr: string, endStr: string): string[] {
  const res: string[] = [];
  const cur = new Date(`${startStr}T00:00:00`);
  const end = new Date(`${endStr}T00:00:00`);
  while (cur <= end) {
    const y = cur.getFullYear();
    const m = String(cur.getMonth() + 1).padStart(2, '0');
    const d = String(cur.getDate()).padStart(2, '0');
    res.push(`${y}-${m}-${d}`);
    cur.setDate(cur.getDate() + 1);
  }
  return res;
}

function getWeekdayLabel(iso: string): { label: string; isWeekend: boolean } {
  const names = ['日', '一', '二', '三', '四', '五', '六'];
  const idx = new Date(`${iso}T00:00:00`).getDay();
  return { label: `周${names[idx]}`, isWeekend: idx === 0 || idx === 6 };
}

export const HeadNursePortal: React.FC<Props> = ({ user, onToast, wsTick }) => {
  const isReadOnlyDirector = user.role === 'DIRECTOR';
  const [activeTab, setActiveTab] = useState<'matrix' | 'audit' | 'swaps' | 'nurses' | 'governance'>(
    isReadOnlyDirector ? 'governance' : 'matrix',
  );

  const [nurses, setNurses] = useState<NurseProfileManageItem[]>([]);
  const [plans, setPlans] = useState<SchedulePlanSummary[]>([]);
  const [selectedPlanId, setSelectedPlanId] = useState<number | null>(null);
  const [planDetail, setPlanDetail] = useState<PlanDetailResponse | null>(null);
  const [swaps, setSwaps] = useState<ManageSwapRequestItem[]>([]);
  const [governance, setGovernance] = useState<GovernanceOverview | null>(null);
  const [dispatchLogs, setDispatchLogs] = useState<DispatchLogItem[]>([]);
  const [loading, setLoading] = useState(false);

  // Mutual agreement swap modal state (2 or more nurses + smart non-degrading recommendations)
  const [showMutualModal, setShowMutualModal] = useState(false);
  const [mutualSlotIds, setMutualSlotIds] = useState<number[]>([]);
  const [mutualSwapPairs, setMutualSwapPairs] = useState<number[][] | null>(null);
  const [mutualRemark, setMutualRemark] = useState('护士私下协商一致协议换班');
  const [mutualPreview, setMutualPreview] = useState<MutualSwapDryRunResult | null>(null);
  const [mutualRecs, setMutualRecs] = useState<MutualSwapRecommendation[]>([]);
  const [recsLoading, setRecsLoading] = useState(false);

  // Selected candidate plan index per swap request
  const [selectedPlanIdxMap, setSelectedPlanIdxMap] = useState<Record<number, number>>({});

  // Modals
  const [showGenModal, setShowGenModal] = useState(false);
  const [genForm, setGenForm] = useState(() => {
    const start = new Date();
    const end = new Date();
    end.setDate(start.getDate() + 15); // Default 16 days = 4 exact "上2休2" cycles!
    const fmt = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    return { plan_name: '心内科一病区 智能排班新周期', start_date: fmt(start), end_date: fmt(end) };
  });

  const [editNurse, setEditNurse] = useState<NurseProfileManageItem | null>(null);
  const [editSlot, setEditSlot] = useState<PlanSlotManage | null>(null);
  const [slotEditNurseId, setSlotEditNurseId] = useState<number>(0);
  const [slotEditShift, setSlotEditShift] = useState<'D' | 'E' | 'N'>('D');
  const [slotEditLocked, setSlotEditLocked] = useState<boolean>(false);

  const loadCore = useCallback(async () => {
    setLoading(true);
    try {
      const [nsR, psR, swR, govR, dlogsR] = await Promise.allSettled([
        apiFetch<NurseProfileManageItem[]>('/api/v1/manage/nurses'),
        apiFetch<SchedulePlanSummary[]>('/api/v1/manage/plans'),
        apiFetch<ManageSwapRequestItem[]>('/api/v1/manage/swap-requests'),
        apiFetch<GovernanceOverview>('/api/v1/manage/governance'),
        apiFetch<DispatchLogItem[]>('/api/v1/manage/dispatch-logs'),
      ]);
      if (nsR.status === 'fulfilled') setNurses(nsR.value);
      if (psR.status === 'fulfilled') {
        const ps = psR.value;
        setPlans(ps);
        setSelectedPlanId((prev) => {
          if (prev && ps.some((p) => p.id === prev)) return prev;
          return ps.length > 0 ? ps[0].id : null;
        });
      }
      if (swR.status === 'fulfilled') setSwaps(swR.value);
      if (govR.status === 'fulfilled') setGovernance(govR.value);
      if (dlogsR.status === 'fulfilled') setDispatchLogs(dlogsR.value);
      if (nsR.status === 'rejected' && psR.status === 'rejected') {
        onToast('网络波动，部分管理数据加载失败，请点刷新重试');
      }
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  const loadPlanDetail = useCallback(async (planId: number) => {
    try {
      const detail = await apiFetch<PlanDetailResponse>(`/api/v1/manage/plans/${planId}`);
      setPlanDetail(detail);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载排班明细失败');
    }
  }, [onToast]);

  useEffect(() => {
    loadCore();
  }, [loadCore, wsTick]);

  useEffect(() => {
    if (selectedPlanId !== null) {
      loadPlanDetail(selectedPlanId);
    }
  }, [selectedPlanId, loadPlanDetail]);

  const pendingSwaps = useMemo(
    () => swaps.filter((s) => ['PENDING', 'CALCULATED', 'NO_SOLUTION'].includes(s.status)),
    [swaps],
  );

  const dateList = useMemo(() => {
    if (!planDetail) return [];
    return buildDateList(planDetail.plan.start_date, planDetail.plan.end_date);
  }, [planDetail]);

  // Matrix lookup: (nurse_id, date) -> PlanSlotManage
  const slotMap = useMemo(() => {
    const map = new Map<string, PlanSlotManage>();
    if (!planDetail) return map;
    for (const s of planDetail.slots) {
      const key = `${s.nurse_id}_${s.shift_date}`;
      // Prefer ACTIVE over REST_APPROVED if both exist on same date
      if (!map.has(key) || s.status === 'ACTIVE') {
        map.set(key, s);
      }
    }
    return map;
  }, [planDetail]);

  const handleGeneratePlan = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      const res = await apiFetch<{ plan_id: number; message: string; audit: AuditReport }>('/api/v1/manage/plans/generate', {
        method: 'POST',
        body: JSON.stringify({ ...genForm, max_time_seconds: 5.0 }),
      });
      onToast(`${res.message} 人性化审查得分：${res.audit.humanity_score} (${res.audit.grade}级)`);
      setShowGenModal(false);
      await loadCore();
      setSelectedPlanId(res.plan_id);
      await loadPlanDetail(res.plan_id);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '智能排班求解失败');
    } finally {
      setLoading(false);
    }
  };

  const handleRunAudit = async () => {
    if (!selectedPlanId) return;
    setLoading(true);
    try {
      const report = await apiFetch<AuditReport>(`/api/v1/manage/plans/${selectedPlanId}/audit`, { method: 'POST' });
      onToast(`审查完成：${report.is_valid ? '临床有效' : '存在硬违规'} · 人性化总分 ${report.humanity_score} (${report.grade}级)`);
      await loadPlanDetail(selectedPlanId);
      setActiveTab('audit');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '执行审查失败');
    } finally {
      setLoading(false);
    }
  };

  const handlePublishPlan = async () => {
    if (!selectedPlanId) return;
    setLoading(true);
    try {
      await apiFetch(`/api/v1/manage/plans/${selectedPlanId}/publish`, { method: 'POST' });
      onToast('排班表已正式发布并推送至全科护士端！');
      await loadCore();
      await loadPlanDetail(selectedPlanId);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '发布被阻断');
    } finally {
      setLoading(false);
    }
  };

  const handleSaveSlotEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editSlot || !selectedPlanId) return;
    try {
      const res = await apiFetch<{ audit: AuditReport }>(`/api/v1/manage/slots/${editSlot.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          nurse_id: slotEditNurseId,
          shift_code: slotEditShift,
          is_locked: slotEditLocked,
          expected_version: editSlot.version,
        }),
      });
      onToast(
        res.audit.is_valid
          ? `微调已保存，即时复审通过！人性化得分：${res.audit.humanity_score} (${res.audit.grade})`
          : `微调已保存，但触发 ${res.audit.hard_violation_cnt} 项硬违规，请前往审查室查看！`,
      );
      setEditSlot(null);
      await loadPlanDetail(selectedPlanId);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '修改班次失败');
    }
  };

  const handleApproveSwap = async (swap: ManageSwapRequestItem) => {
    const idx = selectedPlanIdxMap[swap.id] ?? 0;
    try {
      const res = await apiFetch<{ post_audit_score: number; post_audit_valid: boolean }>(
        `/api/v1/manage/swap-requests/${swap.id}/approve`,
        {
          method: 'POST',
          body: JSON.stringify({
            selected_plan_idx: idx,
            review_comment: '护士长已同意休息并执行系统智能调班方案',
          }),
        },
      );
      onToast(`审批生效！原护士已转休息，顶班与补班已落库（调班后审查得分 ${res.post_audit_score}）`);
      await loadCore();
      if (selectedPlanId) await loadPlanDetail(selectedPlanId);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '审批失败');
    }
  };

  const handleRecalcSwap = async (swapId: number) => {
    try {
      await apiFetch(`/api/v1/manage/swap-requests/${swapId}/recalculate`, { method: 'POST' });
      onToast('已基于最新排班快照重算 Top-3 顶班方案！');
      await loadCore();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '重算失败');
    }
  };

  const handleRejectSwap = async (swapId: number) => {
    const reason = window.prompt('请输入驳回理由：', '当前班次危重病人多且备班紧张，请先联系护士长面商');
    if (!reason) return;
    try {
      await apiFetch(`/api/v1/manage/swap-requests/${swapId}/reject`, {
        method: 'POST',
        body: JSON.stringify({ review_comment: reason }),
      });
      onToast('已驳回该请假调班申请并通知申请人');
      await loadCore();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '操作失败');
    }
  };

  const handleEscalateVoice = async (sw: ManageSwapRequestItem) => {
    try {
      const res = await apiFetch<{ escalated_calls: { phone: string; tts_script: string }[] }>(
        `/api/v1/manage/swap-requests/${sw.id}/escalate-voice`,
        { method: 'POST' },
      );
      const script = res.escalated_calls[0]?.tts_script || sw.voice_text || '';
      if (script) speakPrivacySafeAlert(script, true);
      onToast(`已触发自动语音外呼至护士长手机（已隐藏请假事由保护隐私）`);
      await loadCore();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '触发语音外呼失败');
    }
  };

  const loadMutualRecs = async (sourceSlotId: number) => {
    if (!selectedPlanId) return;
    setRecsLoading(true);
    try {
      const res = await apiFetch<{ recommendations: MutualSwapRecommendation[] }>(
        `/api/v1/manage/plans/${selectedPlanId}/mutual-swap/recommend`,
        { method: 'POST', body: JSON.stringify({ source_slot_id: sourceSlotId, max_results: 6 }) },
      );
      setMutualRecs(res.recommendations);
    } catch {
      setMutualRecs([]);
    } finally {
      setRecsLoading(false);
    }
  };

  const handleRunMutualDryRun = async (overrideSlotIds?: number[], overridePairs?: number[][] | null) => {
    const ids = overrideSlotIds ?? mutualSlotIds;
    const pairs = overridePairs !== undefined ? overridePairs : mutualSwapPairs;
    if (!selectedPlanId || (!pairs && ids.length < 2)) {
      onToast('请至少选择 2 位不同护士的班次槽位进行协议互换/轮换');
      return;
    }
    setLoading(true);
    try {
      const res = await apiFetch<MutualSwapDryRunResult>(`/api/v1/manage/plans/${selectedPlanId}/mutual-swap`, {
        method: 'POST',
        body: JSON.stringify({
          slot_ids: pairs ? [] : ids,
          swap_pairs: pairs,
          remark: mutualRemark,
          dry_run: true,
        }),
      });
      setMutualPreview(res);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '沙盒预检失败');
    } finally {
      setLoading(false);
    }
  };

  const handleCommitMutualSwap = async () => {
    if (!selectedPlanId || (!mutualSwapPairs && mutualSlotIds.length < 2)) return;
    setLoading(true);
    try {
      const res = await apiFetch<MutualSwapDryRunResult>(`/api/v1/manage/plans/${selectedPlanId}/mutual-swap`, {
        method: 'POST',
        body: JSON.stringify({
          slot_ids: mutualSwapPairs ? [] : mutualSlotIds,
          swap_pairs: mutualSwapPairs,
          remark: mutualRemark,
          dry_run: false,
        }),
      });
      onToast(`协议换班已原子生效并自动锁定！其余同事纹丝不动，换班后人性化得分 ${res.after_score} (${res.after_grade}级)`);
      setShowMutualModal(false);
      setMutualSlotIds([]);
      setMutualSwapPairs(null);
      setMutualRecs([]);
      setMutualPreview(null);
      await loadCore();
      await loadPlanDetail(selectedPlanId);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '协议换班执行失败');
    } finally {
      setLoading(false);
    }
  };

  const handleSaveNurseProfile = async (e: React.FormEvent) => {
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
      onToast(`已更新 ${editNurse.full_name} 的年龄、能力与关怀画像！`);
      setEditNurse(null);
      await loadCore();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '更新画像失败');
    }
  };

  const audit = planDetail?.latest_audit ?? null;

  return (
    <div>
      {isReadOnlyDirector && (
        <div style={{ background: '#eff6ff', border: '1px solid #bfdbfe', color: '#1e40af', padding: '10px 16px', borderRadius: 10, marginBottom: 16, fontSize: 13, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <span>
            <strong>护理部领导督导视角（只读宏观管理）</strong>：您可全面审阅病区梯队结构、排班有效性+人性化体检报告、特殊人群关怀达标情况及全链路操作审计日志；一线排班微调与审批权限归属病区护士长。
          </span>
        </div>
      )}
      {/* Top KPI Summary */}
      <div className="stats-grid">
        <div className="stat-card">
          <div className="stat-label">本病区在册护士（含特殊关怀保护）</div>
          <div className="stat-value">
            {nurses.length} <span style={{ fontSize: 13, fontWeight: 500, color: '#64748b' }}>人（高龄/孕哺/康复 {nurses.filter((n) => n.is_pregnant || n.is_lactating || n.is_recovery || n.age >= 45).length} 人）</span>
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">当前排班审查结果</div>
          <div className="stat-value" style={{ color: audit?.is_valid ? '#15803d' : '#dc2626' }}>
            {audit ? `${audit.humanity_score}分 · ${audit.grade}级` : '未审查'}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">临床硬违规数（0 项方可发布）</div>
          <div className="stat-value" style={{ color: (audit?.hard_violation_cnt ?? 0) === 0 ? '#15803d' : '#dc2626' }}>
            {audit?.hard_violation_cnt ?? 0}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">待审批突发请假 / 调班</div>
          <div className="stat-value" style={{ color: pendingSwaps.length > 0 ? '#dc2626' : '#0f766e' }}>
            {pendingSwaps.length} <span style={{ fontSize: 13, fontWeight: 500, color: '#64748b' }}>件</span>
          </div>
        </div>
      </div>

      {/* Navigation Tabs */}
      <div className="tabs">
        <button className={`tab-btn ${activeTab === 'matrix' ? 'active' : ''}`} onClick={() => setActiveTab('matrix')}>
          <CalendarDays size={16} /> 全科排班大盘
        </button>
        <button className={`tab-btn ${activeTab === 'audit' ? 'active' : ''}`} onClick={() => setActiveTab('audit')}>
          <ClipboardCheck size={16} /> 有效性 & 人性化审查室
        </button>
        <button className={`tab-btn ${activeTab === 'swaps' ? 'active' : ''}`} onClick={() => setActiveTab('swaps')}>
          <ShieldAlert size={16} /> 突发请假审批中心
          {pendingSwaps.length > 0 && <span className="badge-count">{pendingSwaps.length}</span>}
        </button>
        <button className={`tab-btn ${activeTab === 'nurses' ? 'active' : ''}`} onClick={() => setActiveTab('nurses')}>
          <Users size={16} /> 护士档案与年龄/能力标记
        </button>
        <button className={`tab-btn ${activeTab === 'governance' ? 'active' : ''}`} onClick={() => setActiveTab('governance')}>
          <BarChart3 size={16} /> 护理部督导与审计日志
        </button>
      </div>

      {/* ==================== TAB 1: FULL SCHEDULE MATRIX ==================== */}
      {activeTab === 'matrix' && (
        <div className="card">
          <div className="card-header">
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <select
                style={{ width: 'auto', minWidth: 260 }}
                value={selectedPlanId ?? ''}
                onChange={(e) => setSelectedPlanId(Number(e.target.value))}
              >
                {plans.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.plan_name} [{p.status}]
                  </option>
                ))}
              </select>
              {planDetail && (
                <span className={`tag ${planDetail.plan.status === 'PUBLISHED' ? 'tag-ok' : 'tag-warn'}`}>
                  {planDetail.plan.status === 'PUBLISHED' ? '已发布生效' : planDetail.plan.status}
                </span>
              )}
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {!isReadOnlyDirector && (
                <>
                  <button
                    className="btn"
                    style={{ borderColor: '#0f766e', color: '#0f766e', background: '#f0fdfa' }}
                    onClick={() => {
                      setMutualSlotIds([]);
                      setMutualSwapPairs(null);
                      setMutualRecs([]);
                      setMutualPreview(null);
                      setShowMutualModal(true);
                    }}
                    disabled={loading || !selectedPlanId}
                  >
                    <ArrowLeftRight size={15} /> 协议换班 (2人/多人)
                  </button>
                  <button className="btn btn-primary" onClick={() => setShowGenModal(true)} disabled={loading}>
                    <Sparkles size={15} /> 一键智能排班 (OR-Tools)
                  </button>
                </>
              )}
              <button className="btn" onClick={handleRunAudit} disabled={loading || !selectedPlanId}>
                <HeartHandshake size={15} /> 执行有效性+人性化审查
              </button>
              <button
                className="btn"
                disabled={loading || !selectedPlanId}
                onClick={async () => {
                  if (!selectedPlanId || !planDetail) return;
                  try {
                    const fname = `${planDetail.plan.plan_name}_${planDetail.plan.start_date}.xlsx`;
                    await apiDownloadFile(`/api/v1/manage/plans/${selectedPlanId}/export-excel`, fname);
                    onToast('已导出 A4 横向上墙 Excel 排班表（含双维审查与逐人关怀表）！');
                  } catch (err) {
                    onToast(err instanceof Error ? err.message : '导出失败');
                  }
                }}
              >
                <Download size={15} /> 导出上墙 Excel
              </button>
              {!isReadOnlyDirector && planDetail && planDetail.plan.status !== 'PUBLISHED' && (
                <button className="btn btn-primary" onClick={handlePublishPlan} disabled={loading}>
                  <Send size={15} /> 发布排班表
                </button>
              )}
              <button className="btn" onClick={() => { loadCore(); if (selectedPlanId) loadPlanDetail(selectedPlanId); }}>
                <RefreshCw size={14} />
              </button>
            </div>
          </div>

          <div style={{ fontSize: 12, color: '#64748b', marginBottom: 12, display: 'flex', gap: 14, flexWrap: 'wrap' }}>
            <span><span className="shift-pill shift-D">白班</span> 08:00-16:00 (3人)</span>
            <span><span className="shift-pill shift-E">小夜</span> 16:00-24:00 (2人)</span>
            <span><span className="shift-pill shift-N">大夜</span> 00:00-08:00 (2人)</span>
            <span><span className="shift-pill shift-REST">休(批)</span> 突发请假获批休息</span>
            {!isReadOnlyDirector && <span>提示：点击任意排班单元格可手工换人或锁定班次（自带乐观锁防冲突 + 即时重审）。</span>}
          </div>

          {planDetail && (
            <div className="table-wrap">
              <table className="matrix-table">
                <thead>
                  <tr>
                    <th className="sticky-col">护士（年龄 / 层级 / 关怀标签）</th>
                    {dateList.map((d) => {
                      const wk = getWeekdayLabel(d);
                      return (
                        <th key={d} className={wk.isWeekend ? 'weekend-col' : ''} style={{ textAlign: 'center' }}>
                          <div>{d.slice(5)}</div>
                          <div style={{ fontSize: 11, fontWeight: 500, color: wk.isWeekend ? '#d97706' : '#64748b' }}>{wk.label}</div>
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  {nurses.map((n) => (
                    <tr key={n.user_id}>
                      <td className="sticky-col">
                        <div style={{ fontWeight: 700, fontSize: 13 }}>
                          {n.full_name} <span style={{ color: '#64748b', fontWeight: 500 }}>{n.age}岁 · {n.nursing_level}</span>
                        </div>
                        <div style={{ marginTop: 2 }}>
                          {n.care_tags.map((t) => (
                            <span
                              key={t}
                              className={`tag ${t.includes('孕') || t.includes('哺') || t.includes('康复') ? 'tag-care' : t.includes('高龄') || t.includes('免大夜') ? 'tag-senior' : t.includes('机动') ? 'tag-float' : ''}`}
                            >
                              {t}
                            </span>
                          ))}
                        </div>
                      </td>
                      {dateList.map((d) => {
                        const wk = getWeekdayLabel(d);
                        const sl = slotMap.get(`${n.user_id}_${d}`);
                        return (
                          <td
                            key={d}
                            className={`matrix-cell ${wk.isWeekend ? 'weekend-col' : ''}`}
                            onClick={() => {
                              if (sl && !isReadOnlyDirector && sl.status === 'ACTIVE') {
                                setEditSlot(sl);
                                setSlotEditNurseId(sl.nurse_id);
                                setSlotEditShift(sl.shift_code);
                                setSlotEditLocked(sl.is_locked);
                              }
                            }}
                          >
                            {!sl ? (
                              <span className="shift-OFF">休</span>
                            ) : sl.status === 'REST_APPROVED' ? (
                              <span className="shift-pill shift-REST">休(批)</span>
                            ) : (
                              <div>
                                <span className={`shift-pill shift-${sl.shift_code}`}>
                                  {SHIFT_SHORT[sl.shift_code]}
                                  {sl.is_locked && <Lock size={10} />}
                                </span>
                                {sl.source_type === 'URGENT_COVER' && <div style={{ fontSize: 10, color: '#1d4ed8', fontWeight: 700 }}>顶班</div>}
                                {sl.source_type === 'MAKEUP_SHIFT' && <div style={{ fontSize: 10, color: '#b45309', fontWeight: 700 }}>补班</div>}
                                {sl.source_type === 'MUTUAL_SWAP' && <div style={{ fontSize: 10, color: '#0f766e', fontWeight: 700 }}>协议换</div>}
                              </div>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* ==================== TAB 2: DUAL-DIMENSION AUDIT DASHBOARD ==================== */}
      {activeTab === 'audit' && (
        <div>
          {!audit ? (
            <div className="card">
              <p>暂无审查报告，请点击上方按钮执行审查。</p>
              <button className="btn btn-primary" onClick={handleRunAudit}>立即运行审查</button>
            </div>
          ) : (
            <>
              <div className="card">
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 16 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
                    <div className={`grade-badge grade-${audit.grade}`}>{audit.grade}</div>
                    <div>
                      <h2 style={{ margin: '0 0 4px', fontSize: 20 }}>
                        人性化综合评分：{audit.humanity_score} / 100
                      </h2>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <span className={`tag ${audit.is_valid ? 'tag-ok' : 'tag-err'}`}>
                          {audit.is_valid ? '临床有效性硬审查：全部通过（0 硬违规）' : `临床无效：存在 ${audit.hard_violation_cnt} 项硬违规`}
                        </span>
                        <span className={`tag ${audit.warning_cnt === 0 ? 'tag-ok' : 'tag-warn'}`}>
                          人文风险提醒：{audit.warning_cnt} 项
                        </span>
                      </div>
                    </div>
                  </div>
                  <button className="btn btn-primary" onClick={handleRunAudit} disabled={loading}>
                    <Play size={14} /> 重新运行深度审查
                  </button>
                </div>

                {/* 6 Dimension Score Bars */}
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 14, marginTop: 20 }}>
                  {audit.dimension_scores.map((dim) => {
                    const pct = Math.round((dim.score / dim.max_score) * 100);
                    return (
                      <div key={dim.key} style={{ border: '1px solid #e2e8f0', borderRadius: 10, padding: 12 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontWeight: 700, fontSize: 13, marginBottom: 6 }}>
                          <span>{dim.label}</span>
                          <span style={{ color: pct >= 85 ? '#15803d' : pct >= 70 ? '#d97706' : '#dc2626' }}>
                            {dim.score} / {dim.max_score}
                          </span>
                        </div>
                        <div className="progress-track">
                          <div className="progress-fill" style={{ width: `${pct}%`, background: pct >= 85 ? '#0f766e' : pct >= 70 ? '#d97706' : '#dc2626' }} />
                        </div>
                        <div style={{ fontSize: 12, color: '#64748b', marginTop: 6 }}>{dim.detail}</div>
                      </div>
                    );
                  })}
                </div>

                {/* Optimization Suggestions */}
                <div style={{ marginTop: 18, padding: 14, background: '#f8fafc', borderRadius: 10, border: '1px solid #e2e8f0' }}>
                  <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 6 }}>审查结论与优化建议：</div>
                  <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, color: '#334155' }}>
                    {audit.suggestions.map((s, idx) => <li key={idx}>{s}</li>)}
                  </ul>
                </div>

                {/* Violations List */}
                {audit.violations.length > 0 && (
                  <div style={{ marginTop: 16 }}>
                    <h4 style={{ margin: '0 0 8px' }}>违规与人文关怀预警明细</h4>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {audit.violations.map((v, i) => (
                        <div
                          key={i}
                          style={{
                            padding: '8px 12px',
                            borderRadius: 8,
                            fontSize: 13,
                            background: v.severity === 'ERROR' ? '#fee2e2' : '#fef3c7',
                            color: v.severity === 'ERROR' ? '#991b1b' : '#92400e',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 8,
                          }}
                        >
                          <AlertTriangle size={15} />
                          <strong>[{v.code}] {v.category}：</strong>
                          <span>{v.message}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* Per-Nurse Wellbeing Diagnosis Table */}
              <div className="card">
                <div className="card-header">
                  <h2 className="card-title"><HeartHandshake size={18} color="#0f766e" /> 逐人关怀体检表（确保照顾到每一位护士）</h2>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>护士</th>
                        <th>年龄 / 层级</th>
                        <th>特殊关怀标签</th>
                        <th>总班(工时)</th>
                        <th>白 / 小夜 / 大夜</th>
                        <th>周末班</th>
                        <th>最长连班</th>
                        <th>碎班 / 碎休</th>
                        <th>最小休隔</th>
                        <th>疲劳指数</th>
                        <th>人性化体检点评</th>
                      </tr>
                    </thead>
                    <tbody>
                      {audit.nurse_wellbeing.map((w) => (
                        <tr key={w.nurse_id}>
                          <td style={{ fontWeight: 700 }}>{w.nurse_name}</td>
                          <td>{w.age}岁 · {w.nursing_level}</td>
                          <td>
                            {w.care_tags.length === 0 ? <span style={{ color: '#94a3b8' }}>常规</span> : w.care_tags.map((t) => (
                              <span key={t} className={`tag ${t.includes('孕') || t.includes('哺') || t.includes('康复') ? 'tag-care' : t.includes('高龄') ? 'tag-senior' : ''}`}>{t}</span>
                            ))}
                          </td>
                          <td style={{ fontWeight: 700 }}>{w.total_shifts}班 ({w.total_hours}h)</td>
                          <td>{w.day_shifts} / {w.evening_shifts} / <strong>{w.night_shifts}</strong></td>
                          <td>{w.weekend_shifts}</td>
                          <td>
                            <span className={`tag ${w.max_consecutive_days > 2 ? 'tag-err' : 'tag-ok'}`}>
                              {w.max_consecutive_days}天
                            </span>
                          </td>
                          <td>{w.fragmented_work_days} / {w.fragmented_rest_days}</td>
                          <td>{w.min_rest_hours !== null ? `${w.min_rest_hours}h` : '-'}</td>
                          <td style={{ minWidth: 110 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                              <div className="progress-track" style={{ flex: 1 }}>
                                <div
                                  className="progress-fill"
                                  style={{
                                    width: `${w.fatigue_index}%`,
                                    background: w.fatigue_level === 'RED' ? '#dc2626' : w.fatigue_level === 'YELLOW' ? '#d97706' : '#15803d',
                                  }}
                                />
                              </div>
                              <span style={{ fontSize: 12, fontWeight: 700 }}>{w.fatigue_index}</span>
                            </div>
                          </td>
                          <td style={{ fontSize: 12, color: '#334155' }}>{w.humanity_comment}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}
        </div>
      )}

      {/* ==================== TAB 3: EMERGENCY SWAP APPROVAL CENTER ==================== */}
      {activeTab === 'swaps' && (
        <div>
          {swaps.length === 0 ? (
            <div className="card">
              <p style={{ color: '#64748b', margin: 0 }}>
                当前暂无突发请假/调班申请。你可以切换到普通护士账号（如 N009 李雪）发起一次班前请假，这里会立即收到强提醒并展示系统预计算的 Top-3 顶班+补班方案。
              </p>
            </div>
          ) : (
            swaps.map((sw) => {
              const isOpen = ['PENDING', 'CALCULATED', 'NO_SOLUTION'].includes(sw.status);
              const chosenIdx = selectedPlanIdxMap[sw.id] ?? 0;
              return (
                <div className="card" key={sw.id} style={{ borderLeft: `4px solid ${isOpen ? (sw.urgency_level === 'URGENT' ? '#dc2626' : '#d97706') : '#0f766e'}` }}>
                  <div className="card-header">
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <strong style={{ fontSize: 16 }}>
                          {sw.applicant_name} 申请临时请假：{sw.target_date} {sw.target_shift_name}
                        </strong>
                        {sw.urgency_level === 'URGENT' && <span className="tag tag-err">2小时内极紧急</span>}
                        <span className={`tag ${sw.status === 'APPROVED' ? 'tag-ok' : sw.status === 'REJECTED' ? 'tag-err' : 'tag-warn'}`}>
                          {sw.status}
                        </span>
                        {sw.is_snapshot_stale && (
                          <span className="tag tag-err">底层排班已变动·方案可能过期</span>
                        )}
                      </div>
                      <div style={{ fontSize: 13, color: '#475569', marginTop: 4 }}>请假事由：{sw.reason}</div>
                    </div>

                    {isOpen && !isReadOnlyDirector && (
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <button
                          className="btn btn-sm"
                          title="仅语音播报姓名、日期与班次，绝不念出私密事由"
                          onClick={() => {
                            const txt = sw.voice_text || `${sw.applicant_name}${sw.target_date}${sw.target_shift_name}请假，请查收。`;
                            speakPrivacySafeAlert(txt, true);
                            onToast(`语音播报中：「${txt}」`);
                          }}
                        >
                          <Volume2 size={13} /> 语音播报(隐事由)
                        </button>
                        <button className="btn btn-sm" onClick={() => handleEscalateVoice(sw)}>
                          <PhoneCall size={13} /> 模拟超时语音外呼
                        </button>
                        <button className="btn btn-sm" onClick={() => handleRecalcSwap(sw.id)}>
                          <RefreshCw size={13} /> 重算最新方案
                        </button>
                        <button className="btn btn-sm" onClick={() => handleRejectSwap(sw.id)}>
                          驳回
                        </button>
                        <button className="btn btn-primary btn-sm" onClick={() => handleApproveSwap(sw)}>
                          <CheckCircle2 size={14} /> 同意请假并执行选中方案
                        </button>
                      </div>
                    )}
                  </div>

                  {/* Pre-computed Top-N Candidate Plans */}
                  <div className="plan-option-grid">
                    {sw.candidate_plans.map((p) => {
                      const isSel = isOpen ? chosenIdx === p.plan_index : sw.selected_plan_idx === p.plan_index;
                      return (
                        <div
                          key={p.plan_index}
                          className={`plan-option ${isSel ? 'selected' : ''}`}
                          onClick={() => isOpen && setSelectedPlanIdxMap((prev) => ({ ...prev, [sw.id]: p.plan_index }))}
                        >
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                            <span className={`tag ${p.alert_level === 'GREEN' ? 'tag-ok' : p.alert_level === 'YELLOW' ? 'tag-warn' : 'tag-err'}`}>
                              方案 {p.plan_index + 1} · {p.strategy_level}
                            </span>
                            <span style={{ fontSize: 12, fontWeight: 700, color: '#0f766e' }}>公平分 {p.fairness_score}</span>
                          </div>
                          <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 4 }}>{p.title}</div>
                          <div style={{ fontSize: 12, color: '#475569', marginBottom: 8 }}>{p.summary}</div>
                          <div style={{ fontSize: 11, color: '#334155', background: '#f8fafc', padding: 8, borderRadius: 6 }}>
                            {p.mutations.map((m, mi) => (
                              <div key={mi}>• {m.description}</div>
                            ))}
                          </div>
                          {p.warnings.length > 0 && (
                            <div style={{ marginTop: 6, fontSize: 11, color: '#b45309' }}>
                              ⚠ {p.warnings.join('；')}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })
          )}

          {/* Multi-Channel SMS & Voice Call Privacy-Safe Dispatch Log */}
          <div className="card">
            <div className="card-header">
              <h2 className="card-title"><PhoneCall size={17} color="#0f766e" /> 短信 / 动态语音 / 电话外呼多通道通知日志（隐私脱敏验证）</h2>
              <span style={{ fontSize: 12, color: '#64748b' }}>语音与短信仅告知「某某何时何班次请假，请查收」，严禁泄露请假事由</span>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>通知通道</th>
                    <th>接收人 / 手机</th>
                    <th>隐私脱敏播报/短信内容</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {dispatchLogs.slice(0, 12).map((lg) => (
                    <tr key={lg.id}>
                      <td style={{ fontSize: 12, color: '#64748b', whiteSpace: 'nowrap' }}>{lg.created_at?.replace('T', ' ').slice(5, 19)}</td>
                      <td>
                        <span className={`tag ${lg.channel === 'VOICE_CALL' ? 'tag-err' : lg.channel === 'SMS' ? 'tag-warn' : 'tag-float'}`}>
                          {lg.channel === 'VOICE_CALL' ? '📞 电话语音外呼' : lg.channel === 'SMS' ? '💬 短信通知' : '🔔 实时推送/语音'}
                        </span>
                      </td>
                      <td style={{ fontSize: 12 }}>
                        <strong>{lg.recipient_name}</strong>
                        <div style={{ color: '#64748b' }}>{lg.recipient_phone || '-'}</div>
                      </td>
                      <td style={{ fontSize: 12 }}>
                        {typeof lg.payload?.sms_content === 'string'
                          ? lg.payload.sms_content
                          : typeof lg.payload?.tts_script === 'string'
                            ? lg.payload.tts_script
                            : typeof lg.payload?.voice_text === 'string'
                              ? lg.payload.voice_text
                              : lg.title}
                      </td>
                      <td><span className="tag tag-ok">{lg.delivery_status}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ==================== TAB 4: NURSE ROSTER & CAPABILITY/AGE MARKING ==================== */}
      {activeTab === 'nurses' && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title"><Users size={18} color="#0f766e" /> 科室护士全维档案（年龄 · 办事能力强度 · 特殊关怀标记）</h2>
            <span style={{ fontSize: 12, color: '#64748b' }}>仅护士长及护理部管理角色可见，普通护士端已严格脱敏隔离</span>
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>工号 / 姓名</th>
                  <th>年龄 / 护龄</th>
                  <th>护理层级</th>
                  <th>应急 / 操作 / 沟通</th>
                  <th>综合能力分</th>
                  <th>特殊关怀与角色标签</th>
                  <th>近期顶班 / 账本</th>
                  <th>护士长私密备注</th>
                  {!isReadOnlyDirector && <th>操作</th>}
                </tr>
              </thead>
              <tbody>
                {nurses.map((n) => (
                  <tr key={n.user_id}>
                    <td>
                      <strong>{n.full_name}</strong>
                      <div style={{ fontSize: 11, color: '#64748b' }}>{n.employee_no}</div>
                    </td>
                    <td>{n.age}岁 / {n.years_of_service}年</td>
                    <td><span className="tag tag-float">{n.nursing_level}</span></td>
                    <td>{n.emergency_skill} / {n.workload_capacity} / {n.communication_skill}</td>
                    <td><strong style={{ color: '#0f766e' }}>{n.capability_score.toFixed(2)}</strong></td>
                    <td>
                      {n.care_tags.length === 0 ? <span style={{ color: '#94a3b8' }}>—</span> : n.care_tags.map((t) => (
                        <span key={t} className={`tag ${t.includes('孕') || t.includes('哺') || t.includes('康复') ? 'tag-care' : t.includes('高龄') ? 'tag-senior' : t.includes('机动') ? 'tag-float' : ''}`}>{t}</span>
                      ))}
                    </td>
                    <td>
                      <div>顶班 {n.recent_urgent_cover_cnt} 次</div>
                      <div style={{ fontSize: 11, color: n.ledger_balance_hours < 0 ? '#d97706' : '#15803d' }}>
                        账本 {n.ledger_balance_hours > 0 ? `+${n.ledger_balance_hours}` : n.ledger_balance_hours}h
                      </div>
                    </td>
                    <td style={{ fontSize: 12, color: '#475569', maxWidth: 220 }}>{n.head_nurse_notes || '—'}</td>
                    {!isReadOnlyDirector && (
                      <td>
                        <button className="btn btn-sm" onClick={() => setEditNurse({ ...n })}>
                          <Edit3 size={13} /> 标记/编辑
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ==================== TAB 5: DIRECTOR GOVERNANCE & AUDIT LOG ==================== */}
      {activeTab === 'governance' && governance && (
        <div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 16, marginBottom: 18 }}>
            <div className="card" style={{ marginBottom: 0 }}>
              <h3 style={{ marginTop: 0, fontSize: 15 }}>护理层级梯队结构（共 {governance.total_nurses} 人）</h3>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {Object.entries(governance.level_distribution).map(([lvl, cnt]) => (
                  <div key={lvl} style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <span className="tag tag-float" style={{ width: 42, textAlign: 'center' }}>{lvl}</span>
                    <div className="progress-track" style={{ flex: 1 }}>
                      <div className="progress-fill" style={{ width: `${Math.round((cnt / Math.max(1, governance.total_nurses)) * 100)}%` }} />
                    </div>
                    <strong style={{ width: 46, textAlign: 'right' }}>{cnt} 人</strong>
                  </div>
                ))}
              </div>
              <div style={{ marginTop: 12, fontSize: 12, color: '#64748b' }}>
                N2+核心骨干：{governance.senior_n2_plus_count} 人 · 带教老师：{governance.mentor_count} 人 · 机动备班池：{governance.float_pool_count} 人
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <h3 style={{ marginTop: 0, fontSize: 15 }}>年龄结构与人文保护人群监控</h3>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
                {Object.entries(governance.age_distribution).map(([grp, cnt]) => (
                  <div key={grp} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 13 }}>
                    <span>{grp}</span>
                    <strong>{cnt} 人</strong>
                  </div>
                ))}
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, paddingTop: 10, borderTop: '1px solid #e2e8f0' }}>
                <span className="tag tag-care">孕期硬保护：{governance.special_care_summary.pregnant}人</span>
                <span className="tag tag-care">哺乳期免大夜：{governance.special_care_summary.lactating}人</span>
                <span className="tag tag-care">康复低负荷：{governance.special_care_summary.recovery}人</span>
                <span className="tag tag-senior">高龄关怀(45+)：{governance.special_care_summary.senior_age}人</span>
                <span className="tag tag-senior">特批免大夜：{governance.special_care_summary.no_night_shift}人</span>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title"><BarChart3 size={18} color="#0f766e" /> 全链路排班与调班审计日志</h2>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>操作人</th>
                    <th>动作类型</th>
                    <th>目标对象</th>
                    <th>关键变更明细</th>
                  </tr>
                </thead>
                <tbody>
                  {governance.audit_logs.map((lg) => (
                    <tr key={lg.id}>
                      <td style={{ fontSize: 12, color: '#64748b', whiteSpace: 'nowrap' }}>{lg.created_at?.replace('T', ' ').slice(0, 19)}</td>
                      <td style={{ fontWeight: 700 }}>{lg.actor_name}</td>
                      <td><span className="tag tag-float">{lg.action}</span></td>
                      <td>{lg.target_type} #{lg.target_id ?? '-'}</td>
                      <td style={{ fontSize: 12, color: '#334155' }}>{JSON.stringify(lg.detail)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ==================== MODAL: ATOMIC MUTUAL SWAP (2 OR MORE NURSES) ==================== */}
      {showMutualModal && planDetail && (
        <div className="modal-backdrop" onClick={() => setShowMutualModal(false)}>
          <div className="modal-card" style={{ maxWidth: 680 }} onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0, display: 'flex', alignItems: 'center', gap: 8 }}>
              <ArrowLeftRight size={18} color="#0f766e" /> 护士私下协议换班（2人互换 / 多人轮换 · 0 影响他人）
            </h3>
            <p style={{ fontSize: 13, color: '#475569', marginTop: 0 }}>
              选择 2~5 位不同护士的已排班次，系统将按所选顺序形成<strong>闭环互换</strong>（2人即 A↔B 互换；3人即 A→B→C→A 轮换），先沙盒校验 16h 反倒班、连上 3 天、骨干配比与孕期保护，确认无误后<strong>原子落库并自动锁定</strong>，全科其他同事纹丝不动。
            </p>

            <div className="form-group">
              <label>第一步：先选出想换掉的班次（选第 1 个后自动推荐不降分对调方案，也可手动继续选 2~5 人轮换）</label>
              <div style={{ display: 'flex', gap: 8 }}>
                <select
                  defaultValue=""
                  onChange={(e) => {
                    const sid = Number(e.target.value);
                    if (!sid) return;
                    if (!mutualSlotIds.includes(sid)) {
                      const nextIds = [...mutualSlotIds, sid];
                      setMutualSlotIds(nextIds);
                      setMutualSwapPairs(null);
                      setMutualPreview(null);
                      if (nextIds.length === 1) {
                        loadMutualRecs(sid);
                      }
                    }
                    e.target.value = '';
                  }}
                >
                  <option value="">-- 选择要加入互换环的班次槽位 --</option>
                  {planDetail.slots
                    .filter((s) => s.status === 'ACTIVE' && !mutualSlotIds.includes(s.id))
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.shift_date} · {SHIFT_SHORT[s.shift_code]} · {s.nurse_name}
                      </option>
                    ))}
                </select>
                {(mutualSlotIds.length > 0 || mutualSwapPairs) && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setMutualSlotIds([]);
                      setMutualSwapPairs(null);
                      setMutualRecs([]);
                      setMutualPreview(null);
                    }}
                  >
                    清空
                  </button>
                )}
              </div>
            </div>

            {/* Smart Non-Degrading Recommendations (2-day Block Swap & Single-day Best Swap) */}
            {mutualSlotIds.length >= 1 && (
              <div style={{ marginBottom: 12, background: '#f0fdfa', border: '1px solid #99f6e4', borderRadius: 10, padding: 10 }}>
                <div style={{ fontSize: 12, fontWeight: 700, color: '#0f766e', marginBottom: 6 }}>
                  ✨ 不降分智能推荐对调（优先推荐「整块2连班对调」完美保上2休2 · 其余16人0变动）：
                </div>
                {recsLoading ? (
                  <div style={{ fontSize: 12, color: '#64748b' }}>正在测算零冲突且不降分的最佳对调组合...</div>
                ) : mutualRecs.length === 0 ? (
                  <div style={{ fontSize: 12, color: '#64748b' }}>暂无自动推荐，请手动继续选择对调班次并点击沙盒预检。</div>
                ) : (
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 8 }}>
                    {mutualRecs.map((rec, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className="btn"
                        style={{ flexDirection: 'column', alignItems: 'flex-start', textAlign: 'left', padding: 9, background: '#fff' }}
                        onClick={() => {
                          if (rec.swap_pairs) {
                            setMutualSwapPairs(rec.swap_pairs);
                            setMutualSlotIds([]);
                            handleRunMutualDryRun([], rec.swap_pairs);
                          } else {
                            setMutualSwapPairs(null);
                            setMutualSlotIds(rec.slot_ids);
                            handleRunMutualDryRun(rec.slot_ids, null);
                          }
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', width: '100%', alignItems: 'center' }}>
                          <span className={`tag ${rec.swap_type === 'BLOCK_2DAY' ? 'tag-ok' : 'tag-float'}`} style={{ margin: 0 }}>
                            {rec.badge}
                          </span>
                          <span style={{ fontSize: 11, fontWeight: 800, color: '#15803d' }}>
                            {rec.after_score}分 ({rec.after_grade})
                          </span>
                        </div>
                        <div style={{ fontSize: 12, fontWeight: 700, marginTop: 4 }}>{rec.title}</div>
                        <div style={{ fontSize: 11, color: '#64748b', fontWeight: 400 }}>{rec.detail}</div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {mutualSlotIds.length > 0 && (
              <div style={{ background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 8, padding: 10, marginBottom: 12 }}>
                <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>当前待换班次序列：</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                  {mutualSlotIds.map((sid, idx) => {
                    const s = planDetail.slots.find((item) => item.id === sid);
                    if (!s) return null;
                    return (
                      <span key={sid} className="tag tag-float" style={{ padding: '4px 9px', fontSize: 12 }}>
                        {idx + 1}. {s.nurse_name} ({s.shift_date} {SHIFT_SHORT[s.shift_code]})
                      </span>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="form-group">
              <label>协议换班备注</label>
              <input className="input" value={mutualRemark} onChange={(e) => setMutualRemark(e.target.value)} />
            </div>

            {mutualPreview && (
              <div style={{ border: `1.5px solid ${mutualPreview.can_execute ? '#15803d' : '#dc2626'}`, background: mutualPreview.can_execute ? '#f0fdf4' : '#fef2f2', borderRadius: 10, padding: 12, marginBottom: 14 }}>
                <div style={{ fontWeight: 700, fontSize: 13, color: mutualPreview.can_execute ? '#15803d' : '#dc2626', marginBottom: 6 }}>
                  {mutualPreview.can_execute
                    ? `✅ 沙盒预检通过！0 硬违规，全科人性化得分：${mutualPreview.before_score} → ${mutualPreview.after_score} (${mutualPreview.after_grade}级)`
                    : `❌ 沙盒预检拦截：存在 ${mutualPreview.hard_errors?.length} 项临床安全冲突！`}
                </div>
                <div style={{ fontSize: 12, color: '#334155', marginBottom: 6 }}>
                  {mutualPreview.swap_preview.map((p) => (
                    <div key={p.slot_id}>
                      • {p.shift_date} {p.shift_name}：<strong>{p.from_nurse_name}</strong> ➔ 改为 <strong>{p.to_nurse_name}</strong>
                    </div>
                  ))}
                </div>
                {mutualPreview.hard_errors && mutualPreview.hard_errors.length > 0 && (
                  <div style={{ fontSize: 12, color: '#b91c1c' }}>
                    {mutualPreview.hard_errors.map((err, i) => <div key={i}>⚠ {err}</div>)}
                  </div>
                )}
              </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn" onClick={() => setShowMutualModal(false)}>取消</button>
              <button type="button" className="btn" onClick={() => handleRunMutualDryRun()} disabled={loading || (!mutualSwapPairs && mutualSlotIds.length < 2)}>
                沙盒预检冲突
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleCommitMutualSwap}
                disabled={loading || !mutualPreview?.can_execute}
              >
                确认原子互换并锁定（不影响他人）
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ==================== MODAL: GENERATE PLAN ==================== */}
      {showGenModal && (
        <div className="modal-backdrop" onClick={() => setShowGenModal(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>一键智能排班（Google OR-Tools CP-SAT）</h3>
            <p style={{ fontSize: 13, color: '#64748b' }}>
              系统将自动结合全科 18 名护士的年龄、N0-N4层级、办事能力、孕期/哺乳期/高龄关怀及“上2休2 + 16h最小间隔”规则，生成全局高人性化排班并立即执行审查。
            </p>
            <form onSubmit={handleGeneratePlan}>
              <div className="form-group">
                <label>排班表名称</label>
                <input className="input" value={genForm.plan_name} onChange={(e) => setGenForm({ ...genForm, plan_name: e.target.value })} required />
              </div>
              <div className="form-group">
                <label>在日历上点选排班起止日期（先点开始日，再点结束日，或点上方快捷周期）</label>
                <CalendarRangePicker
                  startDate={genForm.start_date}
                  endDate={genForm.end_date}
                  onChange={(s, e) => setGenForm((prev) => ({ ...prev, start_date: s, end_date: e }))}
                />
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn" onClick={() => setShowGenModal(false)}>取消</button>
                <button type="submit" className="btn btn-primary" disabled={loading}>
                  {loading ? 'CP-SAT 求解优化中...' : '开始智能排班'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== MODAL: MANUAL SLOT EDIT / LOCK ==================== */}
      {editSlot && (
        <div className="modal-backdrop" onClick={() => setEditSlot(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>手工微调 / 锁定班次（乐观锁 v{editSlot.version}）</h3>
            <p style={{ fontSize: 13, color: '#64748b' }}>日期：{editSlot.shift_date} · 保存后系统将自动运行有效性+人性化复审。</p>
            <form onSubmit={handleSaveSlotEdit}>
              <div className="form-group">
                <label>指派护士</label>
                <select value={slotEditNurseId} onChange={(e) => setSlotEditNurseId(Number(e.target.value))}>
                  {nurses.map((n) => (
                    <option key={n.user_id} value={n.user_id}>
                      {n.full_name} ({n.age}岁 · {n.nursing_level} · 能力{n.capability_score})
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-group">
                <label>班次</label>
                <select value={slotEditShift} onChange={(e) => setSlotEditShift(e.target.value as 'D' | 'E' | 'N')}>
                  <option value="D">白班 (08:00 - 16:00)</option>
                  <option value="E">小夜班 (16:00 - 24:00)</option>
                  <option value="N">大夜班 (00:00 - 08:00)</option>
                </select>
              </div>
              <div className="form-group">
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                  <input type="checkbox" checked={slotEditLocked} onChange={(e) => setSlotEditLocked(e.target.checked)} />
                  {slotEditLocked ? <Lock size={14} /> : <Unlock size={14} />}
                  锁定此班次（后续突发重排引擎不会自动改动此格）
                </label>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn" onClick={() => setEditSlot(null)}>取消</button>
                <button type="submit" className="btn btn-primary">保存并即时复审</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== MODAL: EDIT NURSE PROFILE ==================== */}
      {editNurse && (
        <div className="modal-backdrop" onClick={() => setEditNurse(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>编辑护士画像：{editNurse.full_name} ({editNurse.employee_no})</h3>
            <form onSubmit={handleSaveNurseProfile}>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 10 }}>
                <div className="form-group">
                  <label>年龄</label>
                  <input className="input" type="number" min={18} max={65} value={editNurse.age} onChange={(e) => setEditNurse({ ...editNurse, age: Number(e.target.value) })} />
                </div>
                <div className="form-group">
                  <label>护龄（年）</label>
                  <input className="input" type="number" min={0} max={45} value={editNurse.years_of_service} onChange={(e) => setEditNurse({ ...editNurse, years_of_service: Number(e.target.value) })} />
                </div>
                <div className="form-group">
                  <label>护理层级</label>
                  <select value={editNurse.nursing_level} onChange={(e) => setEditNurse({ ...editNurse, nursing_level: e.target.value as NurseProfileManageItem['nursing_level'] })}>
                    <option value="N0">N0 规培新人</option>
                    <option value="N1">N1 初级护士</option>
                    <option value="N2">N2 临床骨干</option>
                    <option value="N3">N3 主管护师</option>
                    <option value="N4">N4 资深专家</option>
                  </select>
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 10 }}>
                <div className="form-group">
                  <label>应急抢救能力 ({editNurse.emergency_skill}/5)</label>
                  <input type="range" min={1} max={5} value={editNurse.emergency_skill} onChange={(e) => setEditNurse({ ...editNurse, emergency_skill: Number(e.target.value) })} />
                </div>
                <div className="form-group">
                  <label>高强度操作效率 ({editNurse.workload_capacity}/5)</label>
                  <input type="range" min={1} max={5} value={editNurse.workload_capacity} onChange={(e) => setEditNurse({ ...editNurse, workload_capacity: Number(e.target.value) })} />
                </div>
                <div className="form-group">
                  <label>沟通协调能力 ({editNurse.communication_skill}/5)</label>
                  <input type="range" min={1} max={5} value={editNurse.communication_skill} onChange={(e) => setEditNurse({ ...editNurse, communication_skill: Number(e.target.value) })} />
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 14, background: '#f8fafc', padding: 12, borderRadius: 8 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <input type="checkbox" checked={editNurse.can_mentor} onChange={(e) => setEditNurse({ ...editNurse, can_mentor: e.target.checked })} />
                  具备临床带教资格（老带新）
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <input type="checkbox" checked={editNurse.is_float_pool} onChange={(e) => setEditNurse({ ...editNurse, is_float_pool: e.target.checked })} />
                  科室机动/备班池成员
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <input type="checkbox" checked={editNurse.is_pregnant} onChange={(e) => setEditNurse({ ...editNurse, is_pregnant: e.target.checked })} />
                  孕期保护（禁大夜/禁紧急顶班）
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <input type="checkbox" checked={editNurse.is_lactating} onChange={(e) => setEditNurse({ ...editNurse, is_lactating: e.target.checked })} />
                  哺乳期保护（免大夜）
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <input type="checkbox" checked={editNurse.no_night_shift} onChange={(e) => setEditNurse({ ...editNurse, no_night_shift: e.target.checked })} />
                  护士长特批免大夜班
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <input type="checkbox" checked={editNurse.is_recovery} onChange={(e) => setEditNurse({ ...editNurse, is_recovery: e.target.checked })} />
                  病后康复低负荷保护
                </label>
              </div>

              <div className="form-group">
                <label>通勤时间（分钟，用于 2 小时内极紧急调班参考）</label>
                <input className="input" type="number" min={1} max={180} value={editNurse.commute_minutes} onChange={(e) => setEditNurse({ ...editNurse, commute_minutes: Number(e.target.value) })} />
              </div>

              <div className="form-group">
                <label>护士长私密管理备注（普通护士不可见）</label>
                <textarea rows={2} value={editNurse.head_nurse_notes || ''} onChange={(e) => setEditNurse({ ...editNurse, head_nurse_notes: e.target.value })} />
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn" onClick={() => setEditNurse(null)}>取消</button>
                <button type="submit" className="btn btn-primary">保存画像</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
