import React, { useCallback, useEffect, useState } from 'react';
import { LogOut, Smartphone, Stethoscope, Volume2, VolumeX } from 'lucide-react';
import { apiFetch, connectNotificationWS, getToken, setToken } from './api';
import { HeadNursePortal } from './components/HeadNursePortal';
import { HospitalAppSimulator } from './components/HospitalAppSimulator';
import { LoginView } from './components/LoginView';
import { NursePortal } from './components/NursePortal';
import { UserSafeInfo } from './types';
import { isVoiceMuted, setVoiceMuted, speakPrivacySafeAlert } from './utils/voiceAlert';

const ROLE_CN: Record<string, string> = {
  NURSE: '普通护士（个人端）',
  HEAD_NURSE: '护士长（核心管理端）',
  DIRECTOR: '护理部领导（督导端）',
};

export const App: React.FC = () => {
  const [user, setUser] = useState<UserSafeInfo | null>(null);
  const [checking, setChecking] = useState(true);
  const [viewMode, setViewMode] = useState<'pc' | 'hospital_app'>('pc');
  const [muted, setMuted] = useState<boolean>(() => isVoiceMuted());
  const [toast, setToast] = useState<string>('');
  const [wsTick, setWsTick] = useState(0);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(''), 4800);
    return () => clearTimeout(t);
  }, [toast]);

  // Restore session on page refresh
  useEffect(() => {
    const token = getToken();
    if (!token) {
      setChecking(false);
      return;
    }
    apiFetch<UserSafeInfo>('/api/v1/auth/me')
      .then(setUser)
      .catch(() => setToken(null))
      .finally(() => setChecking(false));
  }, []);

  // Connect real-time WebSocket notification channel + automatic privacy-safe voice alert
  useEffect(() => {
    const token = getToken();
    if (!user || !token) return;
    const ws = connectNotificationWS(token, (msg) => {
      showToast(`【实时通知】${msg.title}`);
      if (msg.event_type === 'SWAP_REQUESTED' && typeof msg.payload?.voice_text === 'string') {
        // Speaks ONLY "某某何时何班次请假，请查收" — NEVER speaks the personal leave reason!
        speakPrivacySafeAlert(msg.payload.voice_text);
      }
      setWsTick((v) => v + 1);
    });
    const hb = setInterval(() => {
      if (ws.readyState === WebSocket.OPEN) ws.send('ping');
    }, 25000);
    return () => {
      clearInterval(hb);
      ws.close();
    };
  }, [user, showToast]);

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    setVoiceMuted(next);
    showToast(next ? '已静音动态语音播报' : '已开启隐私保护动态语音播报（仅播报姓名、日期与班次）');
  };

  const handleLogout = () => {
    setToken(null);
    setUser(null);
    setViewMode('pc');
  };

  if (checking) {
    return <div style={{ padding: 48, textAlign: 'center', color: '#64748b' }}>正在加载工作台...</div>;
  }

  if (viewMode === 'hospital_app') {
    return (
      <>
        <HospitalAppSimulator
          initialUser={user}
          onUserChanged={(u) => setUser(u)}
          onExitToPC={() => setViewMode('pc')}
          onLogout={handleLogout}
          onToast={showToast}
          wsTick={wsTick}
        />
        {toast && <div className="toast">{toast}</div>}
      </>
    );
  }

  if (!user) {
    return (
      <LoginView
        onLoginSuccess={(u) => setUser(u)}
        onEnterHospitalApp={() => setViewMode('hospital_app')}
      />
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <Stethoscope size={22} />
          <span>护士智能排班与应急调班系统</span>
          <span className="brand-sub">{user.dept_name}</span>
        </div>
        <div className="topbar-right">
          {user.role !== 'NURSE' && (
            <button
              className="btn btn-sm"
              onClick={toggleMute}
              title="护士请假时仅语音播报「某某何时何班次请假，请查收」，绝不播报隐私事由"
            >
              {muted ? <VolumeX size={14} color="#64748b" /> : <Volume2 size={14} color="#0f766e" />}
              {muted ? '语音已静音' : '语音播报开'}
            </button>
          )}
          <button
            className="btn btn-sm"
            style={{ background: '#f0fdfa', borderColor: '#0f766e', color: '#0f766e' }}
            onClick={() => setViewMode('hospital_app')}
          >
            <Smartphone size={14} /> 切换「医院 App 日历视图」
          </button>
          <div className="user-pill">
            <strong>{user.full_name}</strong>
            <span style={{ color: '#64748b' }}>({user.employee_no})</span>
            <span className="role-chip">{ROLE_CN[user.role] || user.role}</span>
          </div>
          <button className="btn btn-sm" onClick={handleLogout}>
            <LogOut size={14} /> 切换账号
          </button>
        </div>
      </header>

      <main className="main-container">
        {user.role === 'NURSE' ? (
          <NursePortal user={user} onToast={showToast} wsTick={wsTick} />
        ) : (
          <HeadNursePortal user={user} onToast={showToast} wsTick={wsTick} />
        )}
      </main>

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
};

export default App;
