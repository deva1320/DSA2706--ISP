const NON_PROD_DEFAULT_API_BASE =
  import.meta.env.PROD && import.meta.env.MODE !== 'test'
    ? ''
    : 'http://localhost:5000';
const IS_PROD_BUILD =
  import.meta.env.PROD && import.meta.env.MODE !== 'test';

export function resolveApiBaseUrl(
  rawValue = import.meta.env.VITE_API_BASE_URL,
  {
    defaultBase = NON_PROD_DEFAULT_API_BASE,
    isProd = IS_PROD_BUILD,
  } = {}
) {
  const trimmed = String(rawValue ?? '').trim().replace(/\/+$/, '');
  if (!trimmed || trimmed === '/') {
    return isProd ? '' : defaultBase;
  }

  let normalized = trimmed;
  if (normalized.toLowerCase() === '/api') {
    return '';
  }
  if (normalized.toLowerCase().endsWith('/api')) {
    normalized = normalized.slice(0, -4).replace(/\/+$/, '');
  }

  if (isProd) {
    try {
      const parsed = new URL(normalized);
      if (parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1') {
        return '';
      }
    } catch {
      // Relative non-local paths pass through normalized.
    }
  }

  return normalized;
}

export function buildApiUrl(path, baseUrl = API_BASE_URL) {
  const normalizedBase = resolveApiBaseUrl(baseUrl, {
    defaultBase: '',
    isProd: false,
  });
  const rawPath = String(path || '');
  const normalizedPath = rawPath.startsWith('/') ? rawPath : `/${rawPath}`;
  if (!normalizedBase) {
    return normalizedPath;
  }
  return `${normalizedBase}${normalizedPath}`;
}

const API_BASE_URL = resolveApiBaseUrl();

const STATE_CHANGING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);
const MAX_READ_CACHE_ENTRIES = 50;

let csrfTokenCache = null;
const inFlightGets = new Map();
const readCache = new Map();
const connectionListeners = new Set();
const unauthorizedListeners = new Set();
let currentConnectionSnapshot = { state: 'connected', issue: null };

function emitConnectionState(nextSnapshot) {
  currentConnectionSnapshot = nextSnapshot;
  for (const listener of connectionListeners) {
    try {
      listener(currentConnectionSnapshot);
    } catch {
      // Ignore subscriber errors.
    }
  }
}

export function subscribeConnectionStatus(listener) {
  connectionListeners.add(listener);
  listener(currentConnectionSnapshot);
  return () => connectionListeners.delete(listener);
}

export function subscribeUnauthorized(listener) {
  unauthorizedListeners.add(listener);
  return () => unauthorizedListeners.delete(listener);
}

function emitUnauthorized(detail) {
  for (const listener of unauthorizedListeners) {
    try {
      listener(detail);
    } catch {
      // Ignore subscriber errors.
    }
  }
}

export function resetConnectionStatus() {
  emitConnectionState({ state: 'connected', issue: null });
}

const NON_CONNECTIVITY_503_CODES = new Set([
  'STAGE4_MIGRATION_REQUIRED',
  'QR_SIGNING_NOT_CONFIGURED',
]);

function isTransientConnectivityFailure(err) {
  if (err?.code && NON_CONNECTIVITY_503_CODES.has(err.code)) {
    return false;
  }
  return (
    err?.status === 503 ||
    err?.code === 'DATABASE_UNAVAILABLE' ||
    err?.code === 'DATABASE_ERROR' ||
    err?.code === 'NETWORK_ERROR' ||
    err?.code === 'REQUEST_TIMEOUT'
  );
}

export class ApiError extends Error {
  constructor(message, { status = 500, code = 'API_ERROR', details = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function setCsrfToken(token) {
  csrfTokenCache = token || null;
}

export function clearCsrfToken() {
  csrfTokenCache = null;
  readCache.clear();
  inFlightGets.clear();
}

export function invalidateApiCache(prefixes = []) {
  if (!prefixes || prefixes.length === 0) {
    readCache.clear();
    return;
  }
  for (const key of Array.from(readCache.keys())) {
    if (prefixes.some((prefix) => key.startsWith(prefix))) {
      readCache.delete(key);
    }
  }
}

export function getApiBaseUrl() {
  return API_BASE_URL;
}

export function hasFreshApiCache(path) {
  const cached = readCache.get(path);
  return Boolean(cached && cached.expiresAt > Date.now());
}

async function ensureCsrfToken() {
  if (csrfTokenCache) {
    return csrfTokenCache;
  }
  const response = await fetch(buildApiUrl('/api/auth/csrf'), {
    method: 'GET',
    credentials: 'include',
  });
  const payload = await response.json().catch(() => null);
  const token = payload?.data?.csrf_token;
  if (token) {
    csrfTokenCache = token;
  }
  return csrfTokenCache;
}

function setCacheEntry(key, value, ttlMs) {
  if (readCache.size >= MAX_READ_CACHE_ENTRIES) {
    const oldestKey = readCache.keys().next().value;
    if (oldestKey !== undefined) {
      readCache.delete(oldestKey);
    }
  }
  readCache.set(key, {
    payload: value,
    expiresAt: Date.now() + ttlMs,
  });
}

async function executeFetch(path, options, method) {
  const headers = {
    Accept: 'application/json',
    ...(options.body ? { 'Content-Type': 'application/json' } : {}),
    ...(options.headers || {}),
  };

  if (STATE_CHANGING_METHODS.has(method) && options.requiresCsrf !== false) {
    const token = await ensureCsrfToken().catch(() => null);
    if (token) {
      headers['X-CSRF-Token'] = token;
    }
  }

  let response;
  const timeoutMs = options.timeoutMs ?? 15000;
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const externalSignal = options.signal;

  const onExternalAbort = () => {
    controller?.abort(externalSignal?.reason);
  };
  if (externalSignal && controller) {
    if (externalSignal.aborted) {
      controller.abort(externalSignal.reason);
    } else {
      externalSignal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }

  const timer = controller ? setTimeout(() => controller.abort('timeout'), timeoutMs) : null;

  try {
    response = await fetch(buildApiUrl(path), {
      method,
      credentials: 'include',
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
      signal: controller ? controller.signal : undefined,
    });
  } catch (err) {
    if (externalSignal?.aborted) {
      throw new ApiError('Request cancelled.', { status: 0, code: 'REQUEST_ABORTED' });
    }
    const isTimeout = err?.name === 'AbortError' || controller?.signal?.reason === 'timeout';
    throw new ApiError(
      isTimeout
        ? 'The SecurePay server took too long to respond. Please try again.'
        : 'Unable to reach the SecurePay server. Please check your connection.',
      {
        status: 0,
        code: isTimeout ? 'REQUEST_TIMEOUT' : 'NETWORK_ERROR',
        details: err?.message || null,
      }
    );
  } finally {
    if (timer) clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener('abort', onExternalAbort);
    }
  }

  const payload = await response.json().catch(() => null);

  if (payload?.data?.csrf_token) {
    setCsrfToken(payload.data.csrf_token);
  }

  if (!response.ok || payload?.success === false) {
    const errInfo = payload?.error || {};
    if (response.status === 401) {
      readCache.clear();
      csrfTokenCache = null;
      inFlightGets.clear();
      if (!String(path || '').startsWith('/api/auth/')) {
        emitUnauthorized({
          status: 401,
          code: errInfo.code || 'UNAUTHENTICATED',
          message: errInfo.message || 'Your session has expired. Please sign in again.',
        });
      }
    }
    throw new ApiError(
      errInfo.message || `Request failed with status ${response.status}`,
      {
        status: response.status,
        code: errInfo.code || 'REQUEST_FAILED',
        details: errInfo.details || null,
      }
    );
  }

  if (currentConnectionSnapshot.state !== 'connected' || currentConnectionSnapshot.issue) {
    emitConnectionState({ state: 'connected', issue: null });
  }
  return payload;
}

function waitWithSignal(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new ApiError('Request cancelled.', { status: 0, code: 'REQUEST_ABORTED' }));
      return;
    }
    const timer = setTimeout(() => {
      if (signal) signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    function onAbort() {
      clearTimeout(timer);
      reject(new ApiError('Request cancelled.', { status: 0, code: 'REQUEST_ABORTED' }));
    }
    if (signal) {
      signal.addEventListener('abort', onAbort, { once: true });
    }
  });
}

async function executeWithBoundedReadRetry(path, options, method) {
  const maxRetries =
    method === 'GET' ? Math.min(2, Math.max(0, Number(options.retryOnTransient || 0))) : 0;

  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    try {
      return await executeFetch(path, options, method);
    } catch (err) {
      if (err?.code === 'REQUEST_ABORTED' || options.signal?.aborted) {
        throw err;
      }
      const transient = isTransientConnectivityFailure(err);
      if (transient && attempt < maxRetries) {
        emitConnectionState({
          state: 'retrying',
          issue: {
            code: err?.code || 'DATABASE_UNAVAILABLE',
            reason: err?.details?.reason || 'database_unavailable',
            message:
              err?.details?.diagnostic_message ||
              err?.message ||
              'Reconnecting to SecurePay backend...',
          },
        });
        await waitWithSignal(160 * (attempt + 1), options.signal);
        continue;
      }
      if (transient) {
        emitConnectionState({
          state: 'unavailable',
          issue: {
            code: err?.code || 'DATABASE_UNAVAILABLE',
            reason: err?.details?.reason || 'database_unavailable',
            message:
              err?.details?.diagnostic_message ||
              err?.message ||
              'Unable to reach the SecurePay authentication database.',
          },
        });
      }
      throw err;
    }
  }
  throw new ApiError('Request failed.', { status: 500, code: 'REQUEST_FAILED' });
}

function joinInFlightWithSignal(sharedPromise, signal) {
  if (!signal) {
    return sharedPromise;
  }
  if (signal.aborted) {
    return Promise.reject(
      new ApiError('Request cancelled.', { status: 0, code: 'REQUEST_ABORTED' })
    );
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      reject(
        new ApiError('Request cancelled.', { status: 0, code: 'REQUEST_ABORTED' })
      );
    };
    signal.addEventListener('abort', onAbort, { once: true });
    sharedPromise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort);
        resolve(value);
      },
      (err) => {
        signal.removeEventListener('abort', onAbort);
        reject(err);
      }
    );
  });
}

export async function apiRequest(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const cacheTtlMs = method === 'GET' && !options.forceRefresh ? options.cacheTtlMs || 0 : 0;

  if (cacheTtlMs > 0) {
    const cached = readCache.get(path);
    if (cached && cached.expiresAt > Date.now()) {
      return cached.payload;
    }
    if (cached) {
      readCache.delete(path);
    }
  }

  if (method === 'GET' && !options.forceRefresh && inFlightGets.has(path)) {
    return joinInFlightWithSignal(inFlightGets.get(path), options.signal);
  }

  const promise = executeWithBoundedReadRetry(path, options, method).then((payload) => {
    if (cacheTtlMs > 0) {
      setCacheEntry(path, payload, cacheTtlMs);
    }
    return payload;
  });

  if (method === 'GET' && !options.signal) {
    inFlightGets.set(path, promise);
    promise.then(
      () => inFlightGets.delete(path),
      () => inFlightGets.delete(path)
    );
  }

  return promise;
}
