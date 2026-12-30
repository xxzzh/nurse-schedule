import React, { useCallback, useEffect, useState } from 'react';
import { Bell, Calendar, CheckCircle2, Clock, FileWarning, RefreshCw, Send } from 'lucide-react';
import { apiFetch } from '../api';
import { MyLedgerResponse, MySlotItem, MySwapRequestItem, NotificationItem, UserSafeInfo } from '../types';

interface Props {
  user: UserSafeInfo;
  onToast: (msg: string) => void;
  wsTick: number;
}

const SOURCE_LABELS: Record<string, string> = {
  AUTO: '系统排班',
  MANUAL: '护士长微调',
  URGENT_COVER: '应急顶班支援',
  MAKEUP_SHIFT: '智能补班',
};

const SWAP_STATUS_MAP: Record<string, { label: string; cls: string }> = {
  PENDING: { label: '方案计算中', cls: 'tag-warn' },
  CALCULATED: { label: '待护士长审批（已算好顶班方案）', cls: 'tag-warn' },
  NO_SOLUTION: { label: '待护士长特批协调', cls: 'tag-err' },
  APPROVED: { label: '已批准休息并完成智能调班', cls: 'tag-ok' },
  REJECTED: { label: '已驳回', cls: 'tag-err' },
  CANCELLED: { label: '已撤销', cls: '' },
};

export const NursePortal: React.FC<Props> = ({ user, onToast, wsTick }) => {
  const [slots, setSlots] = useState<MySlotItem[]>([]);
  const [swaps, setSwaps] = useState<MySwapRequestItem[]>([]);
  const [ledger, setLedger] = useState<MyLedgerResponse | null>(null);
  const [notifs, setNotifs] = useState<NotificationItem[]>([]);
  const [loading, setLoading] = useState(true);

  const [leaveModalSlot, setLeaveModalSlot] = useState<MySlotItem | null>(null);
  const [leaveReason, setLeaveReason] = useState('');
  const [urgency, setUrgency] = useState<'NORMAL' | 'URGENT'>('NORMAL');
  const [submitting, setSubmitting] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [sR, swR, lgR, nfR] = await Promise.allSettled([
        apiFetch<MySlotItem[]>('/api/v1/my/schedule'),
        apiFetch<MySwapRequestItem[]>('/api/v1/my/swap-requests'),
        apiFetch<MyLedgerResponse>('/api/v1/my/ledger'),
        apiFetch<NotificationItem[]>('/api/v1/my/notifications'),
      ]);
      if (sR.status === 'fulfilled') setSlots(sR.value);
      else onToast(sR.reason instanceof Error ? sR.reason.message : '排班加载失败');
      if (swR.status === 'fulfilled') setSwaps(swR.value);
      if (lgR.status === 'fulfilled') setLedger(lgR.value);
      if (nfR.status === 'fulfilled') setNotifs(nfR.value);
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    loadAll();
  }, [loadAll, wsTick]);

  const handleSubmitLeave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!leaveModalSlot) return;
    setSubmitting(true);
    try {
      const idemKey = `nurse-${user.id}-slot-${leaveModalSlot.slot_id}-${Date.now()}`;
      await apiFetch('/api/v1/my/swap-requests', {
        method: 'POST',
        idempotencyKey: idemKey,
        body: JSON.stringify({
          target_slot_id: leaveModalSlot.slot_id,
          reason: leaveReason,
          urgency_level: urgency,
        }),
      });
      onToast('已向护士长提交班前请假报告，系统已自动预计算顶班与补班方案！');
      setLeaveModalSlot(null);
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
      onToast('已确认收到调班/排班通知');
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '确认失败');
    }
  };

  const handleCancelSwap = async (id: number) => {
    try {
      await apiFetch(`/api/v1/my/swap-requests/${id}/cancel`, { method: 'POST' });
      onToast('已撤销该请假调班申请');
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '撤销失败');
    }
  };

  const activeSlots = slots.filter((s) => s.status === 'ACTIVE');
  const nightCnt = activeSlots.filter((s) => s.shift_code === 'N').length;

  return (
    <div>
      <div className="stats-grid">
        <div className="stat-card">
          <div className="stat-label">我的有效排班总数</div>
          <div className="stat-value">{activeSlots.length} <span style={{ fontSize: 13, fontWeight: 500, color: '#64748b' }}>班 ({activeSlots.length * 8}h)</span></div>
        </div>
        <div className="stat-card">
          <div className="stat-label">本周期大夜班数</div>
          <div className="stat-value">{nightCnt} <span style={{ fontSize: 13, fontWeight: 500, color: '#64748b' }}>次</span></div>
        </div>
        <div className="stat-card">
          <div className="stat-label">工时与调休账本余额</div>
          <div className="stat-value" style={{ color: (ledger?.balance_hours ?? 0) < 0 ? '#d97706' : '#0f766e' }}>
            {(ledger?.balance_hours ?? 0) > 0 ? '+' : ''}{ledger?.balance_hours ?? 0}h
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">待确认消息通知</div>
          <div className="stat-value">{notifs.filter((n) => !n.acked_at).length}</div>
        </div>
      </div>

      {/* My Schedule Card */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title"><Calendar size={18} color="#0f766e" /> 我的个人排班表（仅本人可见）</h2>
          <button className="btn btn-sm" onClick={loadAll} disabled={loading}>
            <RefreshCw size={14} /> 刷新
          </button>
        </div>

        {slots.length === 0 ? (
          <p style={{ color: '#64748b', fontSize: 14 }}>当前暂无已发布的个人排班记录。</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>日期</th>
                  <th>班次</th>
                  <th>工作时段（8小时）</th>
                  <th>来源说明</th>
                  <th>状态</th>
                  <th>突发请假 / 调班操作</th>
                </tr>
              </thead>
              <tbody>
                {slots.map((s) => (
                  <tr key={s.slot_id}>
                    <td style={{ fontWeight: 600 }}>{s.shift_date}</td>
                    <td>
                      <span className={`shift-pill shift-${s.status === 'REST_APPROVED' ? 'REST' : s.shift_code}`}>
                        {s.shift_name} ({s.shift_code})
                      </span>
                    </td>
                    <td><Clock size={13} style={{ verticalAlign: 'middle', marginRight: 4, color: '#64748b' }} />{s.time_window}</td>
                    <td>
                      <span className={`tag ${s.source_type === 'URGENT_COVER' ? 'tag-float' : s.source_type === 'MAKEUP_SHIFT' ? 'tag-warn' : ''}`}>
                        {SOURCE_LABELS[s.source_type] || s.source_type}
                      </span>
                    </td>
                    <td>
                      {s.status === 'REST_APPROVED' ? (
                        <span className="tag tag-ok">护士长已批准休息</span>
                      ) : (
                        <span className="tag">正常排班</span>
                      )}
                    </td>
                    <td>
                      {s.status === 'ACTIVE' ? (
                        <button
                          className="btn btn-sm"
                          onClick={() => {
                            setLeaveModalSlot(s);
                            setUrgency('NORMAL');
                          }}
                        >
                          <FileWarning size={13} /> 班前临时请假/调班
                        </button>
                      ) : (
                        <span style={{ fontSize: 12, color: '#64748b' }}>已调休</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Swap Requests & Notifications Grid */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 18 }}>
        <div className="card">
          <div className="card-header">
            <h2 className="card-title"><Send size={17} color="#0f766e" /> 我的临时请假与智能补班记录</h2>
          </div>
          {swaps.length === 0 ? (
            <p style={{ color: '#64748b', fontSize: 13 }}>暂无请假调班记录。如班前突发情况，可在上方对应班次点击“班前临时请假/调班”。</p>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {swaps.map((sw) => {
                const st = SWAP_STATUS_MAP[sw.status] || { label: sw.status, cls: '' };
                return (
                  <div key={sw.id} style={{ border: '1px solid #e2e8f0', borderRadius: 10, padding: 12 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                      <strong>{sw.target_date} {sw.target_shift_name}</strong>
                      <span className={`tag ${st.cls}`}>{st.label}</span>
                    </div>
                    <div style={{ fontSize: 13, color: '#475569', marginTop: 6 }}>原因：{sw.reason}</div>
                    {sw.status === 'APPROVED' && (
                      <div style={{ marginTop: 6, padding: '6px 10px', background: '#dcfce7', color: '#166534', borderRadius: 6, fontSize: 12 }}>
                        {sw.makeup_date
                          ? `智能调班落位：已为您安排在 ${sw.makeup_date} ${sw.makeup_shift_name || ''} 补班，工时守恒。`
                          : '本次请假已记入个人工时账本(-8h)，后续由系统自动平账。'}
                      </div>
                    )}
                    {sw.review_comment && (
                      <div style={{ fontSize: 12, color: '#64748b', marginTop: 5 }}>护士长意见：{sw.review_comment}</div>
                    )}
                    {['PENDING', 'CALCULATED', 'NO_SOLUTION'].includes(sw.status) && (
                      <button className="btn btn-sm" style={{ marginTop: 8 }} onClick={() => handleCancelSwap(sw.id)}>
                        撤销申请
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title"><Bell size={17} color="#0f766e" /> 实时通知与顶班确认</h2>
          </div>
          {notifs.length === 0 ? (
            <p style={{ color: '#64748b', fontSize: 13 }}>暂无新通知。</p>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {notifs.map((n) => (
                <div key={n.id} style={{ border: '1px solid #e2e8f0', borderRadius: 10, padding: 12, background: n.acked_at ? '#f8fafc' : '#fff' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                    <strong style={{ fontSize: 13 }}>{n.title}</strong>
                    {n.acked_at ? (
                      <span className="tag tag-ok"><CheckCircle2 size={11} style={{ verticalAlign: 'middle' }} /> 已确认</span>
                    ) : (
                      <button className="btn btn-primary btn-sm" onClick={() => handleAck(n.id)}>
                        确认已知晓
                      </button>
                    )}
                  </div>
                  {typeof n.payload?.message === 'string' && (
                    <div style={{ fontSize: 12, color: '#475569', marginTop: 6 }}>{n.payload.message}</div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Work Ledger */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">个人工时与补班/顶班账本流水</h2>
        </div>
        {!ledger || ledger.entries.length === 0 ? (
          <p style={{ color: '#64748b', fontSize: 13 }}>暂无调班/顶班工时变动流水，当前工时完全平衡（0h）。</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>类型</th>
                  <th>工时变动</th>
                  <th>说明</th>
                </tr>
              </thead>
              <tbody>
                {ledger.entries.map((e) => (
                  <tr key={e.id}>
                    <td><span className="tag">{e.entry_type}</span></td>
                    <td style={{ fontWeight: 700, color: e.change_hours >= 0 ? '#15803d' : '#d97706' }}>
                      {e.change_hours > 0 ? `+${e.change_hours}` : e.change_hours} 小时
                    </td>
                    <td>{e.remark}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Emergency Leave Modal */}
      {leaveModalSlot && (
        <div className="modal-backdrop" onClick={() => setLeaveModalSlot(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>班前临时请假 / 智能调班报告</h3>
            <p style={{ fontSize: 13, color: '#475569' }}>
              申请班次：<strong>{leaveModalSlot.shift_date} {leaveModalSlot.shift_name} ({leaveModalSlot.time_window})</strong>
            </p>
            <form onSubmit={handleSubmitLeave}>
              <div className="form-group">
                <label>紧急程度</label>
                <select value={urgency} onChange={(e) => setUrgency(e.target.value as 'NORMAL' | 'URGENT')}>
                  <option value="NORMAL">常规提前报备（距开班 &gt; 2 小时）</option>
                  <option value="URGENT">紧急临近报备（距开班 ≤ 2 小时，优先匹配近距离备班）</option>
                </select>
              </div>
              <div className="form-group">
                <label>请假/调班具体情况说明（将即时推送给护士长）</label>
                <textarea
                  rows={3}
                  value={leaveReason}
                  onChange={(e) => setLeaveReason(e.target.value)}
                  placeholder="例如：今晨突发急性肠胃炎需前往急诊输液，申请今日休息并接受系统调班补回"
                  required
                />
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn" onClick={() => setLeaveModalSlot(null)}>取消</button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? '正在智能计算顶班方案并通知护士长...' : '提交报告并通知护士长'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
