const TOKEN_KEY = 'nurse_schedule_jwt';

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit & { idempotencyKey?: string } = {},
): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  if (options.idempotencyKey) {
    headers['Idempotency-Key'] = options.idempotencyKey;
  }

  const method = (options.method || 'GET').toUpperCase();
  const canRetry = method === 'GET' || Boolean(options.idempotencyKey) || path.includes('/sso-exchange');
  const maxAttempts = canRetry ? 3 : 1;

  let res: Response | null = null;
  let lastErr: unknown = null;

  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      res = await fetch(path, {
        ...options,
        headers,
      });
      if (canRetry && [502, 503, 504].includes(res.status) && attempt < maxAttempts) {
        await new Promise((r) => setTimeout(r, 350 * attempt));
        continue;
      }
      break;
    } catch (err) {
      lastErr = err;
      if (attempt < maxAttempts) {
        await new Promise((r) => setTimeout(r, 350 * attempt));
        continue;
      }
      throw err;
    }
  }

  if (!res) {
    throw (lastErr instanceof Error ? lastErr : new Error('网络连接中断，请稍后重试'));
  }

  if (!res.ok) {
    let msg = `请求失败 (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) {
        msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
      }
    } catch {
      // ignore json parse error
    }
    throw new Error(msg);
  }

  return res.json() as Promise<T>;
}

export async function apiDownloadFile(path: string, fallbackFilename: string): Promise<void> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  const res = await fetch(path, { headers });
  if (!res.ok) {
    throw new Error(`导出失败 (${res.status})`);
  }
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = fallbackFilename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

export function connectNotificationWS(
  token: string,
  onMessage: (data: { title: string; event_type: string; payload: Record<string, unknown> }) => void,
): WebSocket {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${proto}//${window.location.host}/ws/notifications?token=${encodeURIComponent(token)}`);
  ws.onmessage = (evt) => {
    try {
      if (evt.data === 'pong') return;
      const parsed = JSON.parse(evt.data);
      onMessage(parsed);
    } catch {
      // ignore non-json
    }
  };
  return ws;
}
