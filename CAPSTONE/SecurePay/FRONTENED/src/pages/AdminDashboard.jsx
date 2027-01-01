import { Suspense, lazy } from 'react';
import { Route, Routes } from 'react-router-dom';
import { DashboardLayout } from '../layouts/DashboardLayout';
import { PageSkeleton } from '../components/ui/Skeleton';

const AdminOverview = lazy(() => import('./admin/AdminOverview'));
const AdminUsersRoles = lazy(() => import('./admin/AdminUsersRoles'));
const AdminFraudAlerts = lazy(() => import('./admin/AdminFraudAlerts'));
const AdminAuditLogs = lazy(() => import('./admin/AdminAuditLogs'));
const AdminLoginHistory = lazy(() => import('./admin/AdminLoginHistory'));
const AdminTransactions = lazy(() => import('./admin/AdminTransactions'));
const AdminSystemOverview = lazy(() => import('./admin/AdminSystemOverview'));

export function AdminDashboard() {
  return (
    <DashboardLayout
      title="Admin Dashboard"
      subtitle="Role governance, audit logs, and security monitoring"
    >
      <Suspense fallback={<PageSkeleton />}>
        <Routes>
          <Route index element={<AdminOverview />} />
          <Route path="users" element={<AdminUsersRoles />} />
          <Route path="fraud-alerts" element={<AdminFraudAlerts />} />
          <Route path="audit-logs" element={<AdminAuditLogs />} />
          <Route path="login-history" element={<AdminLoginHistory />} />
          <Route path="transactions" element={<AdminTransactions />} />
          <Route path="system" element={<AdminSystemOverview />} />
        </Routes>
      </Suspense>
    </DashboardLayout>
  );
}
