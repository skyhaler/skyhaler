const API = '/api/v1';
const TOKEN_KEY = 'skyhaler_token';
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

export const MIN_PASSWORD = 8;

export function getToken() {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token) {
  try {
    window.localStorage.setItem(TOKEN_KEY, token);
  } catch {
    // Storage unavailable: the session ends when the page closes.
  }
}

export function clearToken() {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // ignore
  }
}

async function request(path, { method = 'GET', body, token } = {}) {
  const headers = {};
  if (body) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`${API}${path}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let message = `Request failed (${res.status}).`;
    try {
      const { detail } = await res.json();
      if (typeof detail === 'string') message = detail;
      else if (Array.isArray(detail) && detail[0]?.msg) message = detail[0].msg;
    } catch {
      // keep the generic message
    }
    const error = new Error(message);
    error.status = res.status;
    throw error;
  }
  return res.status === 204 ? null : res.json();
}

export const register = (payload) => request('/auth/register', { method: 'POST', body: payload });
export const login = (email, password) =>
  request('/auth/login', { method: 'POST', body: { email, password } });
export const resendCode = (email) =>
  request('/auth/resend-code', { method: 'POST', body: { email } });
export const verifyCode = (email, code) =>
  request('/auth/verify', { method: 'POST', body: { email, code } });
export const logoutRequest = (token) => request('/auth/logout', { method: 'POST', token });
export const fetchMe = (token) => request('/me', { token });

// Citizen reports: anyone can send one (a signed-in reporter is stored with it),
// only admins can list and update them.
export const createReport = (payload, token) =>
  request('/reports', { method: 'POST', token, body: payload });
export const fetchReports = (token) => request('/reports', { token });
export const updateReportStatus = (token, id, status) =>
  request(`/reports/${id}`, { method: 'PATCH', token, body: { status } });

export const isValidEmail = (value) => EMAIL_RE.test(value.trim());