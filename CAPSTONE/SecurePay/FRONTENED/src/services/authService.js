import { apiRequest, buildApiUrl, clearCsrfToken, getApiBaseUrl } from './api';

export async function fetchHealth({ signal } = {}) {
  const res = await apiRequest('/api/health', { signal });
  return res.data;
}

export function getGoogleLoginUrl(cid = '') {
  const base = buildApiUrl('/api/auth/google/login', getApiBaseUrl());
  if (!cid) {
    return base;
  }
  return `${base}?cid=${encodeURIComponent(cid)}`;
}

export async function logoutSession() {
  try {
    await apiRequest('/api/auth/logout', {
      method: 'POST',
    });
  } finally {
    clearCsrfToken();
  }
}

export async function fetchCurrentUser({ signal } = {}) {
  const res = await apiRequest('/api/auth/me', {
    method: 'GET',
    timeoutMs: 30_000,
    signal,
  });
  return res.data;
}
