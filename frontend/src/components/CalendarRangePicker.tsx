import React, { useMemo, useState } from 'react';
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';

interface Props {
  startDate: string;
  endDate: string;
  onChange: (start: string, end: string) => void;
  maxDays?: number;
  compact?: boolean;
}

const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六'];

function fmtIso(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function addDays(iso: string, delta: number): string {
  const d = new Date(`${iso}T00:00:00`);
  d.setDate(d.getDate() + delta);
  return fmtIso(d);
}

function diffDaysInclusive(startIso: string, endIso: string): number {
  const a = new Date(`${startIso}T00:00:00`).getTime();
  const b = new Date(`${endIso}T00:00:00`).getTime();
  return Math.round((b - a) / 86400000) + 1;
}

function buildMonthCells(year: number, month: number): { iso: string; day: number; inMonth: boolean; isWeekend: boolean }[] {
  const first = new Date(year, month, 1);
  const start = new Date(year, month, 1 - first.getDay());
  const cells: { iso: string; day: number; inMonth: boolean; isWeekend: boolean }[] = [];
  for (let i = 0; i < 42; i++) {
    const cur = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
    const dow = cur.getDay();
    cells.push({
      iso: fmtIso(cur),
      day: cur.getDate(),
      inMonth: cur.getMonth() === month,
      isWeekend: dow === 0 || dow === 6,
    });
  }
  return cells;
}

export const CalendarRangePicker: React.FC<Props> = ({
  startDate,
  endDate,
  onChange,
  maxDays = 31,
  compact = false,
}) => {
  const todayIso = useMemo(() => fmtIso(new Date()), []);
  const [viewMonth, setViewMonth] = useState(() => {
    const d = startDate ? new Date(`${startDate}T00:00:00`) : new Date();
    return { year: d.getFullYear(), month: d.getMonth() };
  });
  // Track whether user has clicked a new start date and is now picking the end date
  const [pickingEnd, setPickingEnd] = useState(false);
  const [tip, setTip] = useState('');

  const cells = useMemo(() => buildMonthCells(viewMonth.year, viewMonth.month), [viewMonth]);
  const totalDays = startDate && endDate ? diffDaysInclusive(startDate, endDate) : 0;

  const shiftMonth = (delta: number) => {
    const next = new Date(viewMonth.year, viewMonth.month + delta, 1);
    setViewMonth({ year: next.getFullYear(), month: next.getMonth() });
  };

  const applyPresetDays = (days: number) => {
    const baseStart = startDate || todayIso;
    const nextEnd = addDays(baseStart, days - 1);
    setPickingEnd(false);
    setTip('');
    onChange(baseStart, nextEnd);
  };

  const handleCellClick = (iso: string) => {
    setTip('');
    if (!pickingEnd) {
      // First click: set new start date, temporarily set end = start, wait for second click
      onChange(iso, iso);
      setPickingEnd(true);
      return;
    }

    // Second click: finalize range
    let s = startDate;
    let e = iso;
    if (e < s) {
      [s, e] = [e, s];
    }
    const span = diffDaysInclusive(s, e);
    if (span > maxDays) {
      e = addDays(s, maxDays - 1);
      setTip(`单次排班最长支持 ${maxDays} 天，已自动截取为 ${maxDays} 天。`);
    }
    onChange(s, e);
    setPickingEnd(false);
  };

  return (
    <div className={`cal-range-box ${compact ? 'compact' : ''}`}>
      {/* Quick Cycle Presets */}
      <div className="cal-range-presets">
        <span style={{ fontSize: 12, color: '#64748b', fontWeight: 600 }}>快捷周期：</span>
        <button type="button" className={`btn btn-sm ${totalDays === 16 ? 'btn-primary' : ''}`} onClick={() => applyPresetDays(16)}>
          16天 (4周期·推荐)
        </button>
        <button type="button" className={`btn btn-sm ${totalDays === 28 ? 'btn-primary' : ''}`} onClick={() => applyPresetDays(28)}>
          28天 (7周期·月排)
        </button>
        <button type="button" className={`btn btn-sm ${totalDays === 14 ? 'btn-primary' : ''}`} onClick={() => applyPresetDays(14)}>
          14天 (两周)
        </button>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            const d = new Date();
            setViewMonth({ year: d.getFullYear(), month: d.getMonth() });
            onChange(todayIso, addDays(todayIso, 15));
            setPickingEnd(false);
          }}
        >
          从今天起16天
        </button>
      </div>

      {/* Month Navigation */}
      <div className="cal-range-header">
        <button type="button" className="m-icon-btn" onClick={() => shiftMonth(-1)} aria-label="上个月">
          <ChevronLeft size={16} />
        </button>
        <strong style={{ fontSize: 14 }}>
          {viewMonth.year} 年 {viewMonth.month + 1} 月
        </strong>
        <button type="button" className="m-icon-btn" onClick={() => shiftMonth(1)} aria-label="下个月">
          <ChevronRight size={16} />
        </button>
      </div>

      <div className="cal-range-weekdays">
        {WEEKDAYS.map((w) => (
          <div key={w}>{w}</div>
        ))}
      </div>

      <div className="cal-range-grid">
        {cells.map((c) => {
          const isStart = c.iso === startDate;
          const isEnd = c.iso === endDate;
          const inRange = startDate && endDate && c.iso > startDate && c.iso < endDate;
          const isToday = c.iso === todayIso;
          return (
            <button
              key={c.iso}
              type="button"
              className={[
                'cal-range-cell',
                c.inMonth ? '' : 'muted',
                c.isWeekend ? 'wknd' : '',
                isToday ? 'today' : '',
                inRange ? 'in-range' : '',
                isStart ? 'edge-start' : '',
                isEnd ? 'edge-end' : '',
              ]
                .filter(Boolean)
                .join(' ')}
              onClick={() => handleCellClick(c.iso)}
            >
              <span>{c.day}</span>
              {isStart && <small>起</small>}
              {!isStart && isEnd && <small>止</small>}
            </button>
          );
        })}
      </div>

      {/* Selected Summary Banner */}
      <div className="cal-range-footer">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <CalendarDays size={14} color="#0f766e" />
          <strong style={{ fontSize: 13 }}>
            {startDate} 至 {endDate}
          </strong>
          <span className="tag tag-float" style={{ margin: 0 }}>共 {totalDays} 天</span>
          {pickingEnd ? (
            <span className="tag tag-warn" style={{ margin: 0 }}>请在日历上再点选结束日期</span>
          ) : totalDays > 0 && totalDays % 4 === 0 ? (
            <span className="tag tag-ok" style={{ margin: 0 }}>✓ 4的整数倍 · 完美契合上2休2</span>
          ) : (
            <span style={{ fontSize: 11, color: '#64748b' }}>（选 16天 / 28天 等4的倍数可减少边界碎班）</span>
          )}
        </div>
        {tip && <div style={{ fontSize: 11, color: '#b45309', marginTop: 4 }}>{tip}</div>}
      </div>
    </div>
  );
};
