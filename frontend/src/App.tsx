import React, { useCallback, useEffect, useState } from 'react';
import { LogOut, Stethoscope } from 'lucide-react';
import { apiFetch, connectNotificationWS, getToken, setToken } from './api';
import { HeadNursePortal } from './components/HeadNursePortal';
import { LoginView } from './components/LoginView';
import { NursePortal } from './components/NursePortal';
import { UserSafeInfo } from './types';

const ROLE_CN: Record<string, string> = {
  NURSE: '普通护士（个人端）',
  HEAD_NURSE: '护士长（核心管理端）',
  DIRECTOR: '护理部领导（督导端）',
};

export const App: React.FC = () => {
  const [user, setUser] = useState<UserSafeInfo | null>(null);
  const [checking, setChecking] = useState(true);
  const [toast, setToast] = useState<string>('');
  const [wsTick, setWsTick] = useState(0);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(''), 4500);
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

  // Connect real-time WebSocket notification channel after login
  useEffect(() => {
    const token = getToken();
    if (!user || !token) return;
    const ws = connectNotificationWS(token, (msg) => {
      showToast(`【实时通知】${msg.title}`);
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

  const handleLogout = () => {
    setToken(null);
    setUser(null);
  };

  if (checking) {
    return <div style={{ padding: 48, textAlign: 'center', color: '#64748b' }}>正在加载工作台...</div>;
  }

  if (!user) {
    return <LoginView onLoginSuccess={(u) => setUser(u)} />;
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
