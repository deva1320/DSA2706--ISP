const PERF_STORAGE_KEY = 'securepay_login_perf';

function generateCorrelationId() {
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(6);
    crypto.getRandomValues(bytes);
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    return `sp_${hex}`;
  }
  return `sp_${Math.random().toString(16).slice(2, 14).padEnd(12, '0')}`;
}

function nowPerf() {
  if (typeof performance !== 'undefined' && typeof performance.now === 'function') {
    return performance.now();
  }
  return Date.now();
}

function readStoredTrace() {
  if (typeof window === 'undefined' || !window.sessionStorage) {
    return null;
  }
  try {
    const raw = window.sessionStorage.getItem(PERF_STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeStoredTrace(trace) {
  if (typeof window === 'undefined' || !window.sessionStorage) {
    return;
  }
  try {
    window.sessionStorage.setItem(PERF_STORAGE_KEY, JSON.stringify(trace));
  } catch {
    // Ignore storage quota or private browsing errors.
  }
  if (typeof window !== 'undefined') {
    window.__SECUREPAY_LOGIN_PERF__ = trace;
  }
}

export function clearLoginPerfTrace() {
  if (typeof window !== 'undefined' && window.sessionStorage) {
    try {
      window.sessionStorage.removeItem(PERF_STORAGE_KEY);
    } catch {
      // Ignore.
    }
  }
}

export function markLoginPageRendered() {
  const existing = readStoredTrace() || {};
  const next = {
    ...existing,
    loginRenderedPerfMs: Math.round(nowPerf() * 100) / 100,
  };
  writeStoredTrace(next);
  return next.loginRenderedPerfMs;
}

export function startLoginPerfTrace() {
  const cid = generateCorrelationId();
  const existing = readStoredTrace();
  const trace = {
    cid,
    loginRenderedPerfMs: existing?.loginRenderedPerfMs ?? null,
    clickPerfMs: Math.round(nowPerf() * 100) / 100,
    startedAtEpochMs: Date.now(),
    callbackStartPerfMs: null,
    googleAndRedirectMs: null,
    authMeFrontendMs: null,
    backendTiming: null,
    dashboardApiMs: null,
    dashboardReadyMs: null,
    role: null,
  };
  writeStoredTrace(trace);
  return cid;
}

export function markCallbackStarted() {
  const existing = readStoredTrace();
  const callbackStartPerfMs = Math.round(nowPerf() * 100) / 100;
  const wallDeltaMs =
    typeof existing?.startedAtEpochMs === 'number'
      ? Math.max(0, Date.now() - existing.startedAtEpochMs)
      : null;

  const trace = {
    ...(existing || { cid: generateCorrelationId() }),
    callbackStartPerfMs,
    googleAndRedirectMs: wallDeltaMs,
  };
  writeStoredTrace(trace);
  return trace;
}

export function markAuthMeCompleted({ frontendMs, backendTiming = null } = {}) {
  const existing = readStoredTrace();
  if (!existing) {
    return null;
  }
  const trace = {
    ...existing,
    cid: backendTiming?.cid || existing.cid,
    authMeFrontendMs:
      typeof frontendMs === 'number' ? Math.round(frontendMs * 100) / 100 : existing.authMeFrontendMs,
    backendTiming: backendTiming || existing.backendTiming,
  };
  writeStoredTrace(trace);
  return trace;
}

export function markDashboardRendered(role, { dashboardApiMs = null } = {}) {
  const existing = readStoredTrace();
  if (!existing) {
    return null;
  }
  const endPerf = nowPerf();
  const postCallbackRenderMs =
    typeof existing.callbackStartPerfMs === 'number'
      ? Math.max(0, Math.round((endPerf - existing.callbackStartPerfMs) * 100) / 100)
      : null;
  const totalEndToEndMs =
    typeof existing.startedAtEpochMs === 'number'
      ? Math.max(0, Date.now() - existing.startedAtEpochMs)
      : null;

  const trace = {
    ...existing,
    role: role || existing.role,
    dashboardApiMs:
      typeof dashboardApiMs === 'number' ? Math.round(dashboardApiMs * 100) / 100 : existing.dashboardApiMs,
    dashboardReadyMs: postCallbackRenderMs,
    totalEndToEndMs,
  };
  writeStoredTrace(trace);
  clearLoginPerfTrace();
  return trace;
}

export function getLoginPerfSnapshot() {
  if (typeof window !== 'undefined' && window.__SECUREPAY_LOGIN_PERF__) {
    return window.__SECUREPAY_LOGIN_PERF__;
  }
  return readStoredTrace();
}

