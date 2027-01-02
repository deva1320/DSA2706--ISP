const PREFETCHERS = {
  '/customer': () => import('../pages/customer/CustomerOverview'),
  '/customer/scan': () => import('../pages/customer/CustomerScanQR'),
  '/customer/history': () => import('../pages/customer/CustomerHistory'),
  '/customer/profile': () => import('../pages/customer/CustomerProfile'),
  '/merchant': () => import('../pages/merchant/MerchantOverview'),
  '/merchant/generate-qr': () => import('../pages/merchant/MerchantGenerateQR'),
  '/merchant/requests': () => import('../pages/merchant/MerchantRequests'),
  '/merchant/transactions': () => import('../pages/merchant/MerchantRequests'),
  '/merchant/profile': () => import('../pages/merchant/MerchantProfile'),
  '/admin': () => import('../pages/admin/AdminOverview'),
  '/admin/users': () => import('../pages/admin/AdminUsersRoles'),
  '/admin/fraud-alerts': () => import('../pages/admin/AdminFraudAlerts'),
  '/admin/audit-logs': () => import('../pages/admin/AdminAuditLogs'),
  '/admin/login-history': () => import('../pages/admin/AdminLoginHistory'),
  '/admin/transactions': () => import('../pages/admin/AdminTransactions'),
  '/admin/system': () => import('../pages/admin/AdminSystemOverview'),
};

export function prefetchRouteChunk(path) {
  const loader = PREFETCHERS[path];
  if (loader) {
    loader().catch(() => {});
  }
}

const ROLE_PREFETCH_PATHS = {
  customer: ['/customer', '/customer/scan', '/customer/history', '/customer/profile'],
  merchant: ['/merchant', '/merchant/generate-qr', '/merchant/requests', '/merchant/transactions', '/merchant/profile'],
  admin: ['/admin', '/admin/users', '/admin/fraud-alerts', '/admin/audit-logs', '/admin/login-history', '/admin/transactions', '/admin/system'],
};

export function prefetchRoleChunks(role) {
  if (import.meta.env?.MODE === 'test') return;
  const paths = ROLE_PREFETCH_PATHS[role];
  if (!paths || typeof window === 'undefined') return;

  const run = () => {
    for (const path of paths) {
      prefetchRouteChunk(path);
    }
  };

  if (typeof window.requestIdleCallback === 'function') {
    const id = window.requestIdleCallback(run, { timeout: 1500 });
    return () => window.cancelIdleCallback(id);
  }
  const timer = window.setTimeout(run, 250);
  return () => window.clearTimeout(timer);
}

