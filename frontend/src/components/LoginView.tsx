import React, { useEffect, useState } from 'react';
import { ShieldCheck, Stethoscope, UserCheck } from 'lucide-react';
import { apiFetch, setToken } from '../api';
import { DemoAccount, UserSafeInfo } from '../types';

interface Props {
  onLoginSuccess: (user: UserSafeInfo, token: string) => void;
}

export const LoginView: React.FC<Props> = ({ onLoginSuccess }) => {
  const [employeeNo, setEmployeeNo] = useState('HN001');
  const [password, setPassword] = useState('admin123');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [demos, setDemos] = useState<DemoAccount[]>([]);

  useEffect(() => {
    apiFetch<DemoAccount[]>('/api/v1/auth/demo-accounts')
      .then(setDemos)
      .catch(() => {});
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError('');
    try {
      const res = await apiFetch<{ access_token: string; user: UserSafeInfo }>('/api/v1/auth/login', {
        method: 'POST',
        body: JSON.stringify({ employee_no: employeeNo, password }),
      });
      setToken(res.access_token);
      onLoginSuccess(res.user, res.access_token);
    } catch (err) {
      setError(err instanceof Error ? err.message : '登录失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-grid">
        <div className="card" style={{ marginBottom: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, color: '#0f766e', marginBottom: 8 }}>
            <Stethoscope size={28} />
            <h1 style={{ margin: 0, fontSize: 22 }}>护士智能排班与应急调班系统</h1>
          </div>
          <p style={{ color: '#64748b', fontSize: 13, marginTop: 0, marginBottom: 20 }}>
            基于 Google OR-Tools CP-SAT · 三班倒(8h×3) · 上2休2 · 有效性+人性化双维审查 · 双角色严格权限隔离
          </p>

          <form onSubmit={handleSubmit}>
            <div className="form-group">
              <label>医院工号</label>
              <input
                className="input"
                value={employeeNo}
                onChange={(e) => setEmployeeNo(e.target.value)}
                placeholder="例如 HN001 或 N009"
                required
              />
            </div>
            <div className="form-group">
              <label>登录密码</label>
              <input
                className="input"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            {error && (
              <div style={{ background: '#fee2e2', color: '#dc2626', padding: '8px 12px', borderRadius: 8, fontSize: 13, marginBottom: 12 }}>
                {error}
              </div>
            )}
            <button className="btn btn-primary" type="submit" disabled={loading} style={{ width: '100%', justifyContent: 'center', padding: '11px 16px' }}>
              <UserCheck size={16} />
              {loading ? '正在验证身份...' : '登录工作台'}
            </button>
          </form>

          <div style={{ marginTop: 18, padding: '10px 12px', borderRadius: 8, background: '#f8fafc', fontSize: 12, color: '#64748b', display: 'flex', gap: 8 }}>
            <ShieldCheck size={16} style={{ flexShrink: 0, color: '#0f766e', marginTop: 2 }} />
            <span>
              <strong>权限隔离说明：</strong>普通护士端仅可见本人排班、本人工时账本与请假进度，无法查看他人能力打分与私密档案；护士长端拥有全科排班、画像标记、深度审查与应急审批权限。
            </span>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <h3 style={{ marginTop: 0, marginBottom: 6, fontSize: 16 }}>一键切换体验角色（心内科一病区·18人模拟）</h3>
          <p style={{ marginTop: 0, marginBottom: 14, fontSize: 12, color: '#64748b' }}>
            点击下方任意账号自动填入工号与默认密码，可分别体验“护士长工作台”与“普通护士端”：
          </p>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {demos.map((d) => (
              <button
                key={d.employee_no}
                type="button"
                className="btn"
                style={{ justifyContent: 'space-between', padding: '10px 12px', textAlign: 'left' }}
                onClick={() => {
                  setEmployeeNo(d.employee_no);
                  setPassword(d.default_password);
                }}
              >
                <div>
                  <div style={{ fontWeight: 700, fontSize: 14 }}>
                    {d.full_name} <span style={{ color: '#64748b', fontWeight: 500 }}>({d.employee_no})</span>
                  </div>
                  <div style={{ fontSize: 12, color: '#64748b' }}>默认密码：{d.default_password}</div>
                </div>
                <span className={`tag ${d.role === 'HEAD_NURSE' ? 'tag-ok' : d.role === 'DIRECTOR' ? 'tag-float' : ''}`}>
                  {d.role_label}
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
