import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertCircle,
  ArrowLeft,
  Bell,
  BookOpen,
  CalendarDays,
  ClipboardList,
  Clock,
  FileText,
  Home,
  LayoutGrid,
  LogOut,
  Monitor,
  ShieldCheck,
  Smartphone,
  Stethoscope,
  User as UserIcon,
  Users,
  Wifi,
} from 'lucide-react';
import { apiFetch, setToken } from '../api';
import { DemoAccount, UserSafeInfo } from '../types';
import { MobileHeadNurseCalendar } from './MobileHeadNurseCalendar';
import { MobileNurseCalendar } from './MobileNurseCalendar';

interface Props {
  initialUser: UserSafeInfo | null;
  onUserChanged: (user: UserSafeInfo, token: string) => void;
  onExitToPC: () => void;
  onLogout: () => void;
  onToast: (msg: string) => void;
  wsTick: number;
}

const OTHER_HOSPITAL_APPS = [
  { id: 'orders', label: '住院医嘱', icon: ClipboardList, color: '#2563eb', bg: '#dbeafe' },
  { id: 'rounds', label: '移动查房', icon: Stethoscope, color: '#0891b2', bg: '#cffafe' },
  { id: 'critical', label: '危急值预警', icon: AlertCircle, color: '#dc2626', bg: '#fee2e2' },
  { id: 'emr', label: '病历交班', icon: FileText, color: '#7c3aed', bg: '#ede9fe' },
  { id: 'checkin', label: '院内考勤', icon: Clock, color: '#d97706', bg: '#fef3c7' },
  { id: 'infection', label: '院感上报', icon: Activity, color: '#059669', bg: '#d1fae5' },
  { id: 'training', label: '继续教育', icon: BookOpen, color: '#4f46e5', bg: '#e0e7ff' },
];

export const HospitalAppSimulator: React.FC<Props> = ({
  initialUser,
  onUserChanged,
  onExitToPC,
  onLogout,
  onToast,
  wsTick,
}) => {
  const [demos, setDemos] = useState<DemoAccount[]>([]);
  const [activeUser, setActiveUser] = useState<UserSafeInfo | null>(initialUser);
  const [screen, setScreen] = useState<'home' | 'schedule' | 'profile'>('home');
  const [pendingBadge, setPendingBadge] = useState<number>(0);
  const [ssoLogs, setSsoLogs] = useState<string[]>([]);
  const [switching, setSwitching] = useState(false);

  const pushLog = useCallback((line: string) => {
    const t = new Date().toTimeString().slice(0, 8);
    setSsoLogs((prev) => [`[${t}] ${line}`, ...prev].slice(0, 10));
  }, []);

  const performHospitalSSO = useCallback(
    async (empNo: string, openScheduleDirectly: boolean) => {
      setSwitching(true);
      const ticket = `HOSP-SSO-${empNo}-${Date.now().toString().slice(-5)}`;
      pushLog(`医院 App 签发统一身份票据：${ticket}`);
      try {
        const res = await apiFetch<{ access_token: string; user: UserSafeInfo }>('/api/v1/auth/sso-exchange', {
          method: 'POST',
          body: JSON.stringify({
            employee_no: empNo,
            hospital_app_ticket: ticket,
            source_app: 'RENJI_HOSPITAL_MOBILE_APP',
          }),
        });
        setToken(res.access_token);
        setActiveUser(res.user);
        onUserChanged(res.user, res.access_token);
        pushLog(`POST /api/v1/auth/sso-exchange -> 免登成功：${res.user.full_name} (${res.user.role})`);

        if (res.user.role !== 'NURSE') {
          apiFetch<{ status: string }[]>('/api/v1/manage/swap-requests')
            .then((sws) => setPendingBadge(sws.filter((s) => ['PENDING', 'CALCULATED', 'NO_SOLUTION'].includes(s.status)).length))
            .catch(() => setPendingBadge(0));
        } else {
          apiFetch<{ acked_at: string | null }[]>('/api/v1/my/notifications')
            .then((ns) => setPendingBadge(ns.filter((n) => !n.acked_at).length))
            .catch(() => setPendingBadge(0));
        }

        if (openScheduleDirectly) {
          setScreen('schedule');
        }
      } catch (err) {
        onToast(err instanceof Error ? err.message : 'SSO 免登交换失败');
      } finally {
        setSwitching(false);
      }
    },
    [onToast, onUserChanged, pushLog],
  );

  useEffect(() => {
    apiFetch<DemoAccount[]>('/api/v1/auth/demo-accounts')
      .then((list) => {
        setDemos(list);
        if (!initialUser && list.length > 0) {
          performHospitalSSO('HN001', false);
        } else if (initialUser) {
          pushLog(`医院 App 已保持会话：${initialUser.full_name} (${initialUser.employee_no})`);
          if (initialUser.role !== 'NURSE') {
            apiFetch<{ status: string }[]>('/api/v1/manage/swap-requests')
              .then((sws) => setPendingBadge(sws.filter((s) => ['PENDING', 'CALCULATED', 'NO_SOLUTION'].includes(s.status)).length))
              .catch(() => {});
          }
        }
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openScheduleModule = () => {
    if (!activeUser) return;
    pushLog(`点击医院 App【智能排班】图标 -> WebView 无头模式加载日历组件`);
    setScreen('schedule');
  };

  const quickAccounts = demos.filter((d) => ['HN001', 'DIR001', 'N011', 'N009', 'N010', 'N012'].includes(d.employee_no));
  const allNurses = demos.filter((d) => d.role === 'NURSE');

  return (
    <div className="sim-workspace">
      {/* LEFT: REALISTIC HOSPITAL SUPER-APP PHONE CHASSIS */}
      <div className="phone-stage">
        <div className="phone-frame">
          {/* Phone Status Bar */}
          <div className="phone-status-bar">
            <span>18:08</span>
            <div className="phone-notch" />
            <span style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
              <Wifi size={12} /> 5G · 96%
            </span>
          </div>

          {/* Screen Content */}
          <div className="phone-screen">
            {screen === 'home' ? (
              <div className="hosp-home">
                {/* Hospital App Brand Banner */}
                <div className="hosp-banner">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontSize: 11, opacity: 0.85 }}>智慧医院 · 掌上医护办公平台</div>
                      <div style={{ fontSize: 18, fontWeight: 800, marginTop: 2 }}>
                        {activeUser ? `你好，${activeUser.full_name}` : '正在同步医院账号...'}
                      </div>
                    </div>
                    <span className="hosp-role-pill">
                      {activeUser?.role === 'HEAD_NURSE'
                        ? '病区护士长'
                        : activeUser?.role === 'DIRECTOR'
                          ? '护理部领导'
                          : '临床护士'}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, opacity: 0.9, marginTop: 8, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span>{activeUser?.dept_name || '心内科一病区'} · {activeUser?.employee_no || '--'}</span>
                    <button
                      type="button"
                      onClick={() => setScreen('profile')}
                      style={{ border: '1px solid rgba(255,255,255,0.45)', background: 'rgba(255,255,255,0.16)', color: '#fff', borderRadius: 999, padding: '2px 9px', fontSize: 11, fontWeight: 600 }}
                    >
                      切换账号 ▸
                    </button>
                  </div>
                </div>

                {/* Bulletin */}
                <div className="hosp-notice">
                  <Bell size={14} color="#0f766e" style={{ flexShrink: 0 }} />
                  <span>院内公告：心内科「智能排班与人文关怀审查」模块已接入掌上 App，免密直达。</span>
                </div>

                {/* Module Icon Grid */}
                <div className="m-card" style={{ margin: '10px 12px' }}>
                  <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 12, color: '#0f172a' }}>临床常用应用</div>
                  <div className="hosp-app-grid">
                    {/* OUR EMBEDDED MODULE — HIGHLIGHTED */}
                    <button type="button" className="hosp-app-icon featured" onClick={openScheduleModule}>
                      <div className="hosp-icon-box" style={{ background: '#0f766e', color: '#fff' }}>
                        <CalendarDays size={22} />
                        {pendingBadge > 0 && <span className="hosp-badge">{pendingBadge}</span>}
                      </div>
                      <span style={{ fontWeight: 700, color: '#0f766e' }}>智能排班</span>
                    </button>

                    {OTHER_HOSPITAL_APPS.map((item) => {
                      const IconComp = item.icon;
                      return (
                        <button
                          key={item.id}
                          type="button"
                          className="hosp-app-icon"
                          onClick={() => onToast(`【${item.label}】为医院原有 HIS 功能占位，请点击【智能排班】体验嵌入模块`)}
                        >
                          <div className="hosp-icon-box" style={{ background: item.bg, color: item.color }}>
                            <IconComp size={20} />
                          </div>
                          <span>{item.label}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Quick Schedule Entry Banner */}
                <div
                  className="m-card"
                  style={{ margin: '0 12px 12px', cursor: 'pointer', background: 'linear-gradient(135deg, #f0fdfa 0%, #ecfeff 100%)', borderColor: '#99f6e4' }}
                  onClick={openScheduleModule}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 700, fontSize: 13, color: '#0f766e' }}>
                        {activeUser?.role === 'NURSE' ? '📅 查看我的排班日历 / 班前请假' : '📅 进入科室日历排班与突发请假审批'}
                      </div>
                      <div style={{ fontSize: 11, color: '#475569', marginTop: 3 }}>
                        {activeUser?.role === 'NURSE'
                          ? '点击日历查看白/小夜/大夜与上2休2节律，一键报备调班'
                          : pendingBadge > 0
                            ? `当前有 ${pendingBadge} 条突发请假待审批，点击立即查看 Top-3 方案`
                            : '一屏查看每日三班在岗、审查得分与 18 人关怀画像'}
                      </div>
                    </div>
                    <span className="btn btn-primary btn-sm">进入</span>
                  </div>
                </div>
              </div>
            ) : screen === 'schedule' ? (
              <div className="embedded-module-shell">
                {/* Native-feel WebView Header */}
                <div className="m-nav-header">
                  <button type="button" className="m-back-btn" onClick={() => setScreen('home')}>
                    <ArrowLeft size={16} /> 工作台
                  </button>
                  <div style={{ textAlign: 'center' }}>
                    <div style={{ fontWeight: 700, fontSize: 14 }}>
                      {activeUser?.role === 'NURSE' ? '我的排班日历' : '科室智能排班'}
                    </div>
                    <div style={{ fontSize: 10, color: '#64748b' }}>
                      {activeUser?.full_name} · {activeUser?.dept_name}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="tag tag-ok"
                    style={{ margin: 0, fontSize: 10, border: 'none', cursor: 'pointer' }}
                    onClick={() => setScreen('profile')}
                  >
                    切账号
                  </button>
                </div>

                {/* Actual Embedded Calendar Module */}
                {activeUser && (
                  activeUser.role === 'NURSE' ? (
                    <MobileNurseCalendar key={activeUser.id} user={activeUser} onToast={onToast} wsTick={wsTick} />
                  ) : (
                    <MobileHeadNurseCalendar key={activeUser.id} user={activeUser} onToast={onToast} wsTick={wsTick} />
                  )
                )}
              </div>
            ) : (
              /* Native Mobile Profile / Switch Account / Logout Screen */
              <div className="embedded-module-shell">
                <div className="m-nav-header">
                  <button type="button" className="m-back-btn" onClick={() => setScreen('home')}>
                    <ArrowLeft size={16} /> 工作台
                  </button>
                  <strong style={{ fontSize: 14 }}>我的账号与角色切换</strong>
                  <span style={{ width: 48 }} />
                </div>

                <div className="m-body">
                  {/* Current User Card */}
                  <div className="m-card" style={{ background: 'linear-gradient(135deg, #0f766e 0%, #0d9488 100%)', color: '#fff', border: 'none' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <div>
                        <div style={{ fontSize: 17, fontWeight: 800 }}>
                          {activeUser?.full_name || '--'} <span style={{ fontSize: 12, fontWeight: 500, opacity: 0.9 }}>({activeUser?.employee_no})</span>
                        </div>
                        <div style={{ fontSize: 12, opacity: 0.9, marginTop: 4 }}>
                          {activeUser?.dept_name || '心内科一病区'}
                        </div>
                      </div>
                      <span className="hosp-role-pill">
                        {activeUser?.role === 'HEAD_NURSE' ? '病区护士长' : activeUser?.role === 'DIRECTOR' ? '护理部领导' : '临床护士'}
                      </span>
                    </div>
                  </div>

                  {/* Quick Switch Typical Roles */}
                  <div className="m-card">
                    <div className="m-section-title"><Users size={14} color="#0f766e" /> 一键切换体验角色（免密 SSO）</div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 12 }}>
                      {quickAccounts.map((acc) => (
                        <button
                          key={acc.employee_no}
                          type="button"
                          className={`btn btn-sm ${activeUser?.employee_no === acc.employee_no ? 'btn-primary' : ''}`}
                          style={{ justifyContent: 'space-between', padding: '8px 10px' }}
                          disabled={switching}
                          onClick={() => performHospitalSSO(acc.employee_no, true)}
                        >
                          <span>{acc.full_name}</span>
                          <span style={{ opacity: 0.85, fontSize: 11 }}>{acc.employee_no}</span>
                        </button>
                      ))}
                    </div>

                    <div className="form-group" style={{ marginBottom: 0 }}>
                      <label style={{ fontSize: 12 }}>或任选全部 18 名在册护士视角：</label>
                      <select
                        value={activeUser?.role === 'NURSE' ? activeUser.employee_no : ''}
                        disabled={switching}
                        onChange={(e) => {
                          if (e.target.value) performHospitalSSO(e.target.value, true);
                        }}
                      >
                        <option value="">-- 选择任意一位护士进入个人日历 --</option>
                        {allNurses.map((n) => (
                          <option key={n.employee_no} value={n.employee_no}>
                            {n.employee_no} · {n.full_name}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  {/* Mode Switch & Logout Actions */}
                  <div className="m-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <button
                      type="button"
                      className="btn"
                      style={{ width: '100%', justifyContent: 'center', padding: '10px 12px' }}
                      onClick={onExitToPC}
                    >
                      <Monitor size={15} /> 切换到 PC 全科工作台视图
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger"
                      style={{ width: '100%', justifyContent: 'center', padding: '10px 12px' }}
                      onClick={onLogout}
                    >
                      <LogOut size={15} /> 退出当前账号（返回登录页）
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Hospital Super-App Bottom Tab Bar */}
          <div className="phone-tabbar">
            <button type="button" className={screen === 'home' ? 'active' : ''} onClick={() => setScreen('home')}>
              <Home size={18} />
              <span>工作台</span>
            </button>
            <button type="button" className={screen === 'schedule' ? 'active' : ''} onClick={openScheduleModule}>
              <CalendarDays size={18} />
              <span>智能排班</span>
            </button>
            <button type="button" onClick={() => onToast('医院 App 统一消息中心：排班变更通过 Outbox 自动推送至此')}>
              <Bell size={18} />
              <span>消息</span>
            </button>
            <button type="button" className={screen === 'profile' ? 'active' : ''} onClick={() => setScreen('profile')}>
              <UserIcon size={18} />
              <span>我的</span>
            </button>
          </div>
        </div>
      </div>

      {/* RIGHT: DEMO CONTROL & ARCHITECTURE INTEGRATION PANEL */}
      <div className="sim-side-panel">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title"><Smartphone size={18} color="#0f766e" /> 医院掌上 App 融入仿真控制台</h2>
            <button className="btn btn-sm" onClick={onExitToPC}>
              <Monitor size={14} /> 切回 PC 全科工作台
            </button>
          </div>
          <p style={{ fontSize: 13, color: '#475569', marginTop: 0 }}>
            左侧完整模拟了<strong>“医院统一管理 App”</strong>。排班系统被压缩为工作台里的一个<strong>「智能排班」</strong>图标，点击后通过 <code>/api/v1/auth/sso-exchange</code> <strong>免密单点登录</strong>，直接以<strong>日历表</strong>为核心展开（下方紧接调班反馈与审批卡片）。
          </p>

          <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 8 }}>一键切换医院 App 登录身份（自动触发真实 SSO 换票）：</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 8, marginBottom: 12 }}>
            {quickAccounts.map((acc) => (
              <button
                key={acc.employee_no}
                type="button"
                className={`btn btn-sm ${activeUser?.employee_no === acc.employee_no ? 'btn-primary' : ''}`}
                style={{ justifyContent: 'space-between' }}
                disabled={switching}
                onClick={() => performHospitalSSO(acc.employee_no, screen === 'schedule')}
              >
                <span>{acc.full_name}</span>
                <span style={{ opacity: 0.85, fontSize: 11 }}>{acc.employee_no}</span>
              </button>
            ))}
          </div>

          <div className="form-group" style={{ marginBottom: 0 }}>
            <label style={{ fontSize: 12 }}>或从全部 18 名在册护士中任意切换视角：</label>
            <select
              value={activeUser?.role === 'NURSE' ? activeUser.employee_no : ''}
              onChange={(e) => {
                if (e.target.value) performHospitalSSO(e.target.value, true);
              }}
            >
              <option value="">-- 选择任意一位护士进入她的 App 日历 --</option>
              {allNurses.map((n) => (
                <option key={n.employee_no} value={n.employee_no}>
                  {n.employee_no} · {n.full_name}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="card">
          <div className="card-header" style={{ marginBottom: 8 }}>
            <h3 className="card-title" style={{ fontSize: 14 }}><LayoutGrid size={16} color="#0f766e" /> 三视角 App 体验路径建议</h3>
          </div>
          <ol style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, color: '#334155', lineHeight: 1.75 }}>
            <li><strong>护士长视角（林秀芳 HN001）</strong>：在 App 工作台点带红点的「智能排班」 $\to$ 看月历每日三色在岗数与红标 $\to$ 点带红标日期看当天三班明细与「突发请假审批」Top-3 方案一键批准 $\to$ 点底部「18人画像 / 审查体检」抽屉。</li>
            <li><strong>普通护士视角（马晓琳 N011 / 李雪 N009）</strong>：月历直接用彩色标签呈现白/小夜/大夜/休 $\to$ 点某上班日发起班前请假 $\to$ 下方实时查看调班与补班计划反馈（严格看不到他人隐私与评分）。</li>
            <li><strong>管理督导视角（郭明慧 DIR001）</strong>：日历只读审阅 + 点击底部「审查体检」「督导日志」抽屉检查梯队合规与操作留痕。</li>
          </ol>
        </div>

        <div className="card">
          <div className="card-header" style={{ marginBottom: 8 }}>
            <h3 className="card-title" style={{ fontSize: 14 }}><ShieldCheck size={16} color="#0f766e" /> 实时医院 App 融合通信日志（SSO / WebView）</h3>
          </div>
          <div style={{ background: '#0f172a', color: '#a7f3d0', fontFamily: 'Consolas, monospace', fontSize: 11.5, padding: 12, borderRadius: 8, minHeight: 140, maxHeight: 200, overflowY: 'auto' }}>
            {ssoLogs.length === 0 ? (
              <div>等待医院 App 事件...</div>
            ) : (
              ssoLogs.map((l, idx) => <div key={idx} style={{ marginBottom: 4 }}>{l}</div>)
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
