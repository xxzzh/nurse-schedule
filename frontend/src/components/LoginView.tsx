import React, { useEffect, useState } from 'react';
import { ShieldCheck, Smartphone, Stethoscope, UserCheck } from 'lucide-react';
import { apiFetch, setToken } from '../api';
import { DemoAccount, UserSafeInfo } from '../types';

interface Props {
  onLoginSuccess: (user: UserSafeInfo, token: string) => void;
  onEnterHospitalApp: () => void;
}

export const LoginView: React.FC<Props> = ({ onLoginSuccess, onEnterHospitalApp }) => {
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

  const managers = demos.filter((d) => d.role !== 'NURSE');
  const nurses = demos.filter((d) => d.role === 'NURSE');

  return (
    <div className="login-page">
      <div className="login-grid" style={{ maxWidth: 1080 }}>
        <div className="card" style={{ marginBottom: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, color: '#0f766e', marginBottom: 8 }}>
            <Stethoscope size={28} />
            <h1 style={{ margin: 0, fontSize: 22 }}>护士智能排班与应急调班系统</h1>
          </div>
          <p style={{ color: '#64748b', fontSize: 13, marginTop: 0, marginBottom: 20 }}>
            基于 Google OR-Tools CP-SAT · 三班倒(8h×3) · 上2休2 · 有效性+人性化双维审查 · 三视角权限隔离
          </p>

          <form onSubmit={handleSubmit}>
            <div className="form-group">
              <label>医院工号</label>
              <input
                className="input"
                value={employeeNo}
                onChange={(e) => setEmployeeNo(e.target.value)}
                placeholder="例如 HN001、DIR001 或 N001~N018"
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
              {loading ? '正在验证身份...' : '登录 PC 端全科工作台'}
            </button>
          </form>

          <button
            type="button"
            className="btn"
            onClick={onEnterHospitalApp}
            style={{
              width: '100%',
              justifyContent: 'center',
              padding: '11px 16px',
              marginTop: 10,
              background: '#f0fdfa',
              borderColor: '#0f766e',
              color: '#0f766e',
            }}
          >
            <Smartphone size={16} />
            预览「融入医院掌上办公 App」移动端日历效果（免密 SSO 仿真）
          </button>

          <div style={{ marginTop: 18, padding: '12px 14px', borderRadius: 8, background: '#f8fafc', fontSize: 12, color: '#475569', display: 'flex', gap: 8 }}>
            <ShieldCheck size={16} style={{ flexShrink: 0, color: '#0f766e', marginTop: 2 }} />
            <div>
              <strong>三大角色视角说明：</strong>
              <ul style={{ margin: '6px 0 0', paddingLeft: 16 }}>
                <li><strong>护士长视角（HN001）</strong>：全科 18 人排班大盘、年龄/能力画像标记、有效性+人性化审查、突发请假 Top-3 方案审批。</li>
                <li><strong>管理督导视角（DIR001）</strong>：护理部宏观看板、全科梯队与人文保护合规督导、全链路排班操作审计日志（只读防越权篡改）。</li>
                <li><strong>普通护士视角（N001~N018）</strong>：严格隐私隔离，仅可见本人排班日历、工时账本与班前临时请假/调班进度。</li>
              </ul>
            </div>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <h3 style={{ marginTop: 0, marginBottom: 6, fontSize: 16 }}>
            一键切换角色（心内科一病区：2 管理 + {nurses.length} 护士 = 共 {demos.length} 人）
          </h3>
          <p style={{ marginTop: 0, marginBottom: 12, fontSize: 12, color: '#64748b' }}>
            点击下方任意账号自动填入工号与默认密码（管理端密码 <code>admin123</code>，护士端密码 <code>nurse123</code>）：
          </p>

          <div style={{ fontSize: 12, fontWeight: 700, color: '#0f766e', marginBottom: 6 }}>一、护士长 & 护理部管理视角</div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 14 }}>
            {managers.map((d) => (
              <button
                key={d.employee_no}
                type="button"
                className="btn"
                style={{
                  justifyContent: 'space-between',
                  padding: '9px 11px',
                  textAlign: 'left',
                  borderColor: employeeNo === d.employee_no ? '#0f766e' : undefined,
                  background: employeeNo === d.employee_no ? '#f0fdfa' : undefined,
                }}
                onClick={() => {
                  setEmployeeNo(d.employee_no);
                  setPassword(d.default_password);
                }}
              >
                <div>
                  <div style={{ fontWeight: 700, fontSize: 13 }}>{d.full_name} ({d.employee_no})</div>
                  <div style={{ fontSize: 11, color: '#64748b' }}>{d.role_label}</div>
                </div>
              </button>
            ))}
          </div>

          <div style={{ fontSize: 12, fontWeight: 700, color: '#334155', marginBottom: 6 }}>
            二、全部 {nurses.length} 名在册普通护士视角（密码均为 nurse123）
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6, maxHeight: 330, overflowY: 'auto', paddingRight: 4 }}>
            {nurses.map((d) => (
              <button
                key={d.employee_no}
                type="button"
                className="btn btn-sm"
                style={{
                  justifyContent: 'space-between',
                  padding: '7px 9px',
                  borderColor: employeeNo === d.employee_no ? '#0f766e' : undefined,
                  background: employeeNo === d.employee_no ? '#f0fdfa' : undefined,
                }}
                onClick={() => {
                  setEmployeeNo(d.employee_no);
                  setPassword(d.default_password);
                }}
              >
                <span style={{ fontWeight: 700 }}>{d.full_name}</span>
                <span style={{ fontSize: 11, color: '#64748b' }}>{d.employee_no}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
