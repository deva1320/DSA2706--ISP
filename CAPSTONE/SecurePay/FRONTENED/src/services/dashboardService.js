import { apiRequest, invalidateApiCache } from './api';

const DASHBOARD_CACHE_TTL_MS = 15_000;
const READ_RETRY_COUNT = 1;

function emitNotificationsUpdated() {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent('securepay:notifications-updated'));
  }
}

export async function fetchCustomerDashboard({ forceRefresh = false, signal } = {}) {
  const res = await apiRequest('/api/customer/dashboard', {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function fetchCustomerPayments({
  q = '',
  status = '',
  dateFrom = '',
  dateTo = '',
  includeHidden = false,
  page = 1,
  perPage = 15,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (q.trim()) params.set('q', q.trim());
  if (status) params.set('status', status);
  if (dateFrom) params.set('date_from', dateFrom);
  if (dateTo) params.set('date_to', dateTo);
  if (includeHidden) params.set('include_hidden', 'true');

  const res = await apiRequest(`/api/customer/payments?${params.toString()}`, {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function verifyCustomerQr(qrData) {
  try {
    const res = await apiRequest('/api/customer/verify-qr', {
      method: 'POST',
      body: { qr_data: qrData },
      timeoutMs: 12_000,
    });
    return res.data;
  } finally {
    invalidateApiCache(['/api/customer/', '/api/merchant/', '/api/admin/']);
  }
}

export async function confirmCustomerPayment({ request_id, confirmation_token }) {
  try {
    const res = await apiRequest('/api/customer/payments/confirm', {
      method: 'POST',
      body: { request_id, confirmation_token },
      timeoutMs: 12_000,
    });
    emitNotificationsUpdated();
    return res.data;
  } finally {
    invalidateApiCache([
      '/api/customer/',
      '/api/merchant/',
      '/api/admin/',
      '/api/notifications',
    ]);
  }
}

export async function cancelCustomerPayment({ request_id, confirmation_token }) {
  try {
    const res = await apiRequest('/api/customer/payments/cancel', {
      method: 'POST',
      body: { request_id, confirmation_token },
      timeoutMs: 12_000,
    });
    emitNotificationsUpdated();
    return res.data;
  } finally {
    invalidateApiCache([
      '/api/customer/',
      '/api/merchant/',
      '/api/admin/',
      '/api/notifications',
    ]);
  }
}

export async function hideCustomerPayment(transactionId) {
  const res = await apiRequest(`/api/customer/payments/${transactionId}/hide`, {
    method: 'POST',
  });
  invalidateApiCache(['/api/customer/', '/api/admin/audit-logs']);
  return res.data;
}

export async function fetchMerchantDashboard({ forceRefresh = false, signal } = {}) {
  const res = await apiRequest('/api/merchant/dashboard', {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function fetchMerchantRequests({
  q = '',
  status = '',
  dateFrom = '',
  dateTo = '',
  page = 1,
  perPage = 15,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (q.trim()) params.set('q', q.trim());
  if (status) params.set('status', status);
  if (dateFrom) params.set('date_from', dateFrom);
  if (dateTo) params.set('date_to', dateTo);

  const res = await apiRequest(`/api/merchant/requests?${params.toString()}`, {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function cancelMerchantPendingRequest(requestId) {
  try {
    const res = await apiRequest(
      `/api/merchant/requests/${encodeURIComponent(requestId)}/cancel`,
      { method: 'POST', timeoutMs: 12_000 }
    );
    emitNotificationsUpdated();
    return res.data;
  } finally {
    invalidateApiCache([
      '/api/merchant/',
      '/api/customer/',
      '/api/admin/',
      '/api/notifications',
    ]);
  }
}

export async function createMerchantQrRequest({
  amount,
  currency,
  expiry_minutes,
  description,
}) {
  const res = await apiRequest('/api/merchant/qr-requests', {
    method: 'POST',
    body: { amount, currency, expiry_minutes, description },
    timeoutMs: 12_000,
  });
  invalidateApiCache(['/api/merchant/', '/api/admin/']);
  return res.data;
}

export async function updateMerchantProfile({ merchant_name }) {
  const res = await apiRequest('/api/merchant/profile', {
    method: 'PATCH',
    body: { merchant_name },
  });
  invalidateApiCache(['/api/merchant/', '/api/customer/', '/api/admin/']);
  return res.data;
}

export async function fetchAdminOverview({ forceRefresh = false, signal } = {}) {
  const res = await apiRequest('/api/admin/overview', {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function fetchAdminUsers({
  q = '',
  role = '',
  status = '',
  page = 1,
  perPage = 10,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (q.trim()) params.set('q', q.trim());
  if (role) params.set('role', role);
  if (status) params.set('status', status);

  const res = await apiRequest(`/api/admin/users?${params.toString()}`, {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function updateAdminUserRole(userId, { role, reason }) {
  const res = await apiRequest(`/api/admin/users/${userId}/role`, {
    method: 'PATCH',
    body: { role, reason },
  });
  invalidateApiCache(['/api/admin/']);
  return res.data;
}

export async function fetchAdminAuditLogs({
  q = '',
  action = '',
  userId = '',
  dateFrom = '',
  dateTo = '',
  page = 1,
  perPage = 15,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (q.trim()) params.set('q', q.trim());
  if (action.trim()) params.set('action', action.trim());
  if (String(userId).trim()) params.set('user_id', String(userId).trim());
  if (dateFrom) params.set('date_from', dateFrom);
  if (dateTo) params.set('date_to', dateTo);

  const res = await apiRequest(`/api/admin/audit-logs?${params.toString()}`, {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function fetchAdminFraudAlerts({
  status = '',
  severity = '',
  alertType = '',
  dateFrom = '',
  dateTo = '',
  page = 1,
  perPage = 15,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (status) params.set('status', status);
  if (severity) params.set('severity', severity);
  if (alertType) params.set('alert_type', alertType);
  if (dateFrom) params.set('date_from', dateFrom);
  if (dateTo) params.set('date_to', dateTo);

  const res = await apiRequest(`/api/admin/fraud-alerts?${params.toString()}`, {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function updateAdminFraudAlert(alertId, { status, note }) {
  const res = await apiRequest(`/api/admin/fraud-alerts/${alertId}`, {
    method: 'PATCH',
    body: { status, note },
  });
  invalidateApiCache(['/api/admin/']);
  return res.data;
}

export async function fetchAdminTransactions({
  q = '',
  status = '',
  customerId = '',
  merchantId = '',
  dateFrom = '',
  dateTo = '',
  page = 1,
  perPage = 15,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (q.trim()) params.set('q', q.trim());
  if (status) params.set('status', status);
  if (String(customerId).trim()) params.set('customer_id', String(customerId).trim());
  if (String(merchantId).trim()) params.set('merchant_id', String(merchantId).trim());
  if (dateFrom) params.set('date_from', dateFrom);
  if (dateTo) params.set('date_to', dateTo);

  const res = await apiRequest(`/api/admin/transactions?${params.toString()}`, {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function fetchAdminLoginHistory({
  q = '',
  eventType = '',
  dateFrom = '',
  dateTo = '',
  page = 1,
  perPage = 15,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (q.trim()) params.set('q', q.trim());
  if (eventType) params.set('event_type', eventType);
  if (dateFrom) params.set('date_from', dateFrom);
  if (dateTo) params.set('date_to', dateTo);

  const res = await apiRequest(`/api/admin/login-history?${params.toString()}`, {
    cacheTtlMs: DASHBOARD_CACHE_TTL_MS,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function fetchNotifications({
  unreadOnly = false,
  page = 1,
  perPage = 10,
  forceRefresh = false,
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (unreadOnly) params.set('unread_only', 'true');

  const res = await apiRequest(`/api/notifications?${params.toString()}`, {
    cacheTtlMs: 5_000,
    forceRefresh,
    signal,
    retryOnTransient: READ_RETRY_COUNT,
  });
  return res.data;
}

export async function markNotificationRead(notificationId) {
  const res = await apiRequest(`/api/notifications/${notificationId}/read`, {
    method: 'PATCH',
  });
  invalidateApiCache(['/api/notifications']);
  return res.data;
}

export async function markAllNotificationsRead() {
  const res = await apiRequest('/api/notifications/read-all', {
    method: 'POST',
  });
  invalidateApiCache(['/api/notifications']);
  return res.data;
}

export function prefetchDashboardForRoute(routePath) {
  const normalized = String(routePath || '').replace(/\/+$/, '') || '/';
  if (normalized === '/customer') {
    fetchCustomerDashboard().catch(() => {});
  } else if (normalized === '/merchant') {
    fetchMerchantDashboard().catch(() => {});
  } else if (normalized === '/admin') {
    fetchAdminOverview().catch(() => {});
  }
}
