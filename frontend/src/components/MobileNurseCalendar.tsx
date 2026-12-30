import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Bell, CheckCircle2, ChevronLeft, ChevronRight, Clock, FileWarning, RefreshCw } from 'lucide-react';
import { apiFetch } from '../api';
import { MyLedgerResponse, MySlotItem, MySwapRequestItem, NotificationItem, UserSafeInfo } from '../types';

interface Props {
  user: UserSafeInfo;
  onToast: (msg: string) => void;
  wsTick: number;
}

const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六'];
const SHIFT_SHORT: Record<string, string> = { D: '白', E: '小夜', N: '大夜' };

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

export const MobileNurseCalendar: React.FC<Props> = ({ user, onToast, wsTick }) => {
  const todayIso = useMemo(() => fmtDate(new Date()), []);
  const [viewMonth, setViewMonth] = useState(() => {
    const now = new Date();
    return { year: now.getFullYear(), month: now.getMonth() };
  });
  const [selectedDate, setSelectedDate] = useState<string>(todayIso);

  const [slots, setSlots] = useState<MySlotItem[]>([]);
  const [swaps, setSwaps] = useState<MySwapRequestItem[]>([]);
  const [ledger, setLedger] = useState<MyLedgerResponse | null>(null);
  const [notifs, setNotifs] = useState<NotificationItem[]>([]);

  const [leaveSlot, setLeaveSlot] = useState<MySlotItem | null>(null);
  const [leaveReason, setLeaveReason] = useState('');
  const [urgency, setUrgency] = useState<'NORMAL' | 'URGENT'>('NORMAL');
  const [submitting, setSubmitting] = useState(false);

  const loadAll = useCallback(async () => {
    const [sRes, swRes, lgRes, nfRes] = await Promise.allSettled([
      apiFetch<MySlotItem[]>('/api/v1/my/schedule'),
      apiFetch<MySwapRequestItem[]>('/api/v1/my/swap-requests'),
      apiFetch<MyLedgerResponse>('/api/v1/my/ledger'),
      apiFetch<NotificationItem[]>('/api/v1/my/notifications'),
    ]);

    if (sRes.status === 'fulfilled') {
      const s = sRes.value;
      setSlots(s);
      if (s.length > 0 && !s.some((item) => item.shift_date === todayIso)) {
        const firstActive = s.find((item) => item.status === 'ACTIVE') || s[0];
        if (firstActive) {
          setSelectedDate(firstActive.shift_date);
          const d = new Date(`${firstActive.shift_date}T00:00:00`);
          setViewMonth({ year: d.getFullYear(), month: d.getMonth() });
        }
      }
    } else {
      onToast(sRes.reason instanceof Error ? sRes.reason.message : '加载个人排班失败');
    }
    if (swRes.status === 'fulfilled') setSwaps(swRes.value);
    if (lgRes.status === 'fulfilled') setLedger(lgRes.value);
    if (nfRes.status === 'fulfilled') setNotifs(nfRes.value);
  }, [onToast, todayIso]);

  useEffect(() => {
    loadAll();
  }, [loadAll, wsTick, user.id]);

  const slotByDate = useMemo(() => {
    const map = new Map<string, MySlotItem>();
    for (const sl of slots) {
      if (!map.has(sl.shift_date) || sl.status === 'ACTIVE') {
        map.set(sl.shift_date, sl);
      }
    }
    return map;
  }, [slots]);

  const cells = useMemo(() => buildMonthGrid(viewMonth.year, viewMonth.month), [viewMonth]);
  const selectedSlot = slotByDate.get(selectedDate) ?? null;

  const shiftMonth = (delta: number) => {
    const next = new Date(viewMonth.year, viewMonth.month + delta, 1);
    setViewMonth({ year: next.getFullYear(), month: next.getMonth() });
  };

  const handleSubmitLeave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!leaveSlot) return;
    setSubmitting(true);
    try {
      await apiFetch('/api/v1/my/swap-requests', {
        method: 'POST',
        idempotencyKey: `app-nurse-${user.id}-${leaveSlot.slot_id}-${Date.now()}`,
        body: JSON.stringify({
          target_slot_id: leaveSlot.slot_id,
          reason: leaveReason,
          urgency_level: urgency,
        }),
      });
      onToast('已通过医院 App 上报护士长，系统已预计算顶班与补班方案！');
      setLeaveSlot(null);
      setLeaveReason('');
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '提交失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleAck = async (id: number) => {
    try {
      await apiFetch(`/api/v1/my/notifications/${id}/ack`, { method: 'POST' });
      onToast('已确认收到通知');
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '操作失败');
    }
  };

  const activeCount = slots.filter((s) => s.status === 'ACTIVE').length;

  return (
    <div className="m-body">
      {/* Compact Header Summary Strip */}
      <div className="m-kpi-strip">
        <div>
          <div className="m-kpi-label">本周期排班</div>
          <div className="m-kpi-val">{activeCount} 班 · {activeCount * 8}h</div>
        </div>
        <div>
          <div className="m-kpi-label">工时/调休账本</div>
          <div className="m-kpi-val" style={{ color: (ledger?.balance_hours ?? 0) < 0 ? '#d97706' : '#0f766e' }}>
            {(ledger?.balance_hours ?? 0) > 0 ? '+' : ''}{ledger?.balance_hours ?? 0}h
          </div>
        </div>
        <button className="btn btn-sm" style={{ padding: '5px 8px' }} onClick={loadAll} title="刷新">
          <RefreshCw size={13} />
        </button>
      </div>

      {/* Interactive Month Calendar */}
      <div className="m-card">
        <div className="m-cal-header">
          <button className="m-icon-btn" onClick={() => shiftMonth(-1)}><ChevronLeft size={16} /></button>
          <strong>{viewMonth.year}年 {viewMonth.month + 1}月</strong>
          <button className="m-icon-btn" onClick={() => shiftMonth(1)}><ChevronRight size={16} /></button>
        </div>

        <div className="m-cal-weekdays">
          {WEEKDAYS.map((w) => <div key={w}>{w}</div>)}
        </div>

        <div className="m-cal-grid">
          {cells.map((c) => {
            const sl = slotByDate.get(c.iso);
            const isSel = c.iso === selectedDate;
            const isToday = c.iso === todayIso;
            return (
              <button
                key={c.iso}
                type="button"
                className={`m-cal-cell ${c.inMonth ? '' : 'muted'} ${isSel ? 'selected' : ''} ${isToday ? 'today' : ''}`}
                onClick={() => setSelectedDate(c.iso)}
              >
                <span className="m-cal-day">{c.day}</span>
                {sl ? (
                  <span className={`m-cal-badge shift-${sl.status === 'REST_APPROVED' ? 'REST' : sl.shift_code}`}>
                    {sl.status === 'REST_APPROVED' ? '休批' : SHIFT_SHORT[sl.shift_code]}
                    {sl.source_type === 'URGENT_COVER' ? '顶' : sl.source_type === 'MAKEUP_SHIFT' ? '补' : ''}
                  </span>
                ) : (
                  <span className="m-cal-rest">休</span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Selected Day Action Card */}
      <div className="m-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <strong style={{ fontSize: 14 }}>{selectedDate} 班次详情</strong>
          {selectedSlot ? (
            <span className={`shift-pill shift-${selectedSlot.status === 'REST_APPROVED' ? 'REST' : selectedSlot.shift_code}`}>
              {selectedSlot.status === 'REST_APPROVED' ? '已批休息' : `${selectedSlot.shift_name} (${selectedSlot.shift_code})`}
            </span>
          ) : (
            <span className="tag tag-ok">当日休息（上2休2）</span>
          )}
        </div>

        {selectedSlot ? (
          <>
            <div style={{ fontSize: 12, color: '#475569', display: 'flex', alignItems: 'center', gap: 6, marginBottom: 10 }}>
              <Clock size={13} />
              <span>工作时段：{selectedSlot.time_window}（8小时）</span>
              {selectedSlot.source_type === 'URGENT_COVER' && <span className="tag tag-float">应急顶班</span>}
              {selectedSlot.source_type === 'MAKEUP_SHIFT' && <span className="tag tag-warn">智能补班</span>}
            </div>
            {selectedSlot.status === 'ACTIVE' ? (
              <button
                className="btn btn-primary"
                style={{ width: '100%', justifyContent: 'center' }}
                onClick={() => {
                  setLeaveSlot(selectedSlot);
                  setUrgency('NORMAL');
                }}
              >
                <FileWarning size={14} /> 临时有事 · 班前请假并申请智能调班
              </button>
            ) : (
              <div style={{ fontSize: 12, color: '#15803d', background: '#dcfce7', padding: '7px 10px', borderRadius: 8 }}>
                护士长已批准您当日休息，请安心休整。
              </div>
            )}
          </>
        ) : (
          <div style={{ fontSize: 12, color: '#64748b' }}>
            今日为您安排的完整休息日，注意调节生物钟与休息。
          </div>
        )}
      </div>

      {/* Feedback & Reschedule Plan Tracker */}
      <div className="m-card">
        <div className="m-section-title">我的调班反馈与补班计划</div>
        {swaps.length === 0 ? (
          <div style={{ fontSize: 12, color: '#64748b' }}>暂无请假调班记录。点击上方日历中任意上班日期即可发起班前请假。</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {swaps.map((sw) => (
              <div key={sw.id} style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 10, fontSize: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <strong>{sw.target_date} {sw.target_shift_name}</strong>
                  <span className={`tag ${sw.status === 'APPROVED' ? 'tag-ok' : sw.status === 'REJECTED' ? 'tag-err' : 'tag-warn'}`}>
                    {sw.status === 'APPROVED' ? '已批准并调班' : sw.status === 'CALCULATED' ? '待护士长审批' : sw.status}
                  </span>
                </div>
                <div style={{ color: '#475569', marginTop: 4 }}>事由：{sw.reason}</div>
                {sw.status === 'APPROVED' && (
                  <div style={{ marginTop: 5, background: '#dcfce7', color: '#166534', padding: '5px 8px', borderRadius: 6 }}>
                    {sw.makeup_date
                      ? `补班安排：已智能调至 ${sw.makeup_date} ${sw.makeup_shift_name || ''}`
                      : '已记入工时账本(-8h)，后续自动抵扣'}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Notifications */}
      <div className="m-card">
        <div className="m-section-title"><Bell size={13} /> 医院 App 实时通知</div>
        {notifs.length === 0 ? (
          <div style={{ fontSize: 12, color: '#64748b' }}>暂无未读通知。</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {notifs.slice(0, 5).map((n) => (
              <div key={n.id} style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 10, fontSize: 12, background: n.acked_at ? '#f8fafc' : '#fff' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <strong style={{ fontSize: 12 }}>{n.title}</strong>
                  {n.acked_at ? (
                    <span className="tag tag-ok"><CheckCircle2 size={10} /> 已确认</span>
                  ) : (
                    <button className="btn btn-primary btn-sm" style={{ padding: '3px 8px', fontSize: 11 }} onClick={() => handleAck(n.id)}>
                      确认
                    </button>
                  )}
                </div>
                {typeof n.payload?.message === 'string' && (
                  <div style={{ color: '#475569', marginTop: 4 }}>{n.payload.message}</div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Bottom Sheet: Submit Leave */}
      {leaveSlot && (
        <div className="m-sheet-backdrop" onClick={() => setLeaveSlot(null)}>
          <div className="m-sheet" onClick={(e) => e.stopPropagation()}>
            <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 6 }}>班前临时请假报告</div>
            <div style={{ fontSize: 12, color: '#64748b', marginBottom: 10 }}>
              申请休息：{leaveSlot.shift_date} {leaveSlot.shift_name} ({leaveSlot.time_window})
            </div>
            <form onSubmit={handleSubmitLeave}>
              <div className="form-group">
                <label>紧急程度</label>
                <select value={urgency} onChange={(e) => setUrgency(e.target.value as 'NORMAL' | 'URGENT')}>
                  <option value="NORMAL">常规提前报备（距开班 &gt; 2h）</option>
                  <option value="URGENT">紧急临近报备（距开班 ≤ 2h）</option>
                </select>
              </div>
              <div className="form-group">
                <label>具体事由（将弹窗推送给护士长）</label>
                <textarea
                  rows={3}
                  value={leaveReason}
                  onChange={(e) => setLeaveReason(e.target.value)}
                  placeholder="例如：突发不适需就医，申请今日休息并接受系统调班补回"
                  required
                />
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <button type="button" className="btn" style={{ flex: 1, justifyContent: 'center' }} onClick={() => setLeaveSlot(null)}>取消</button>
                <button type="submit" className="btn btn-primary" style={{ flex: 2, justifyContent: 'center' }} disabled={submitting}>
                  {submitting ? '正在计算方案...' : '上报护士长'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
