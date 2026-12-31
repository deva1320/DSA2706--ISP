import { apiRequest, buildApiUrl, clearCsrfToken, getApiBaseUrl } from './api';

export async function fetchHealth({ signal } = {}) {
  const res = await apiRequest('/api/health', { signal });
  return res.data;
}

export function getGoogleLoginUrl() {
  return buildApiUrl('/api/auth/google/login', getApiBaseUrl());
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

export async function fetchCurrentUser() {
  const res = await apiRequest('/api/auth/me', {
    method: 'GET',
  });
  return res.data;
}
