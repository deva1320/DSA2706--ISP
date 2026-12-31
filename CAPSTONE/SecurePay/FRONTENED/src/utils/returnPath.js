import { MAX_QR_DEEPLINK_BYTES } from './qrParser';

const POST_LOGIN_RETURN_KEY = 'securepay_post_login_path';

const FORBIDDEN_RETURN_QUERY_KEYS = new Set([
  'token',
  'access_token',
  'id_token',
  'refresh_token',
  'csrf',
  'csrf_token',
  'secret',
  'code',
  'state',
  'password',
]);

function getRoleBasePath(role) {
  switch (role) {
    case 'customer':
      return '/customer';
    case 'merchant':
      return '/merchant';
    case 'admin':
      return '/admin';
    default:
      return null;
  }
}

function hasControlCharacters(value) {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code < 32 || code === 127) {
      return true;
    }
  }
  return false;
}

export function isSafeInternalReturnPath(candidate, requiredRole = null) {
  if (typeof candidate !== 'string' || !candidate.trim()) {
    return false;
  }
  if (candidate.length > MAX_QR_DEEPLINK_BYTES) {
    return false;
  }
  if (!candidate.startsWith('/') || candidate.startsWith('//')) {
    return false;
  }
  if (candidate.includes('\\') || hasControlCharacters(candidate)) {
    return false;
  }

  let parsed;
  try {
    parsed = new URL(candidate, 'https://securepay.local');
  } catch {
    return false;
  }
  if (parsed.origin !== 'https://securepay.local') {
    return false;
  }

  for (const key of parsed.searchParams.keys()) {
    if (FORBIDDEN_RETURN_QUERY_KEYS.has(key.toLowerCase())) {
      return false;
    }
  }

  const pathname = parsed.pathname;
  if (requiredRole) {
    const base = getRoleBasePath(requiredRole);
    return Boolean(base && (pathname === base || pathname.startsWith(`${base}/`)));
  }

  return (
    pathname === '/customer' ||
    pathname.startsWith('/customer/') ||
    pathname === '/merchant' ||
    pathname.startsWith('/merchant/') ||
    pathname === '/admin' ||
    pathname.startsWith('/admin/')
  );
}

export function savePendingReturnPath(locationLike) {
  if (typeof window === 'undefined' || !window.sessionStorage) return;
  if (!locationLike) return;

  const path =
    typeof locationLike === 'string'
      ? locationLike
      : `${locationLike.pathname || ''}${locationLike.search || ''}`;

  if (!isSafeInternalReturnPath(path)) {
    return;
  }

  try {
    window.sessionStorage.setItem(POST_LOGIN_RETURN_KEY, path);
  } catch {
    // Ignore sessionStorage quota/privacy restrictions cleanly.
  }
}

export function consumePendingReturnPath(role) {
  if (typeof window === 'undefined' || !window.sessionStorage) return null;

  let stored = null;
  try {
    stored = window.sessionStorage.getItem(POST_LOGIN_RETURN_KEY);
    window.sessionStorage.removeItem(POST_LOGIN_RETURN_KEY);
  } catch {
    return null;
  }

  return isSafeInternalReturnPath(stored, role) ? stored : null;
}

export function clearPendingReturnPath() {
  if (typeof window === 'undefined' || !window.sessionStorage) return;
  try {
    window.sessionStorage.removeItem(POST_LOGIN_RETURN_KEY);
  } catch {
    // Ignore storage access errors.
  }
}
