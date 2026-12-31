import { Suspense, lazy } from 'react';
import { Route, Routes } from 'react-router-dom';
import { DashboardLayout } from '../layouts/DashboardLayout';
import { PageSkeleton } from '../components/ui/Skeleton';

const CustomerOverview = lazy(() => import('./customer/CustomerOverview'));
const CustomerScanQR = lazy(() => import('./customer/CustomerScanQR'));
const CustomerHistory = lazy(() => import('./customer/CustomerHistory'));
const CustomerProfile = lazy(() => import('./customer/CustomerProfile'));

export function CustomerDashboard() {
  return (
    <DashboardLayout
      title="Customer Dashboard"
      subtitle="QR scanning and payment verification workspace"
    >
      <Suspense fallback={<PageSkeleton />}>
        <Routes>
          <Route index element={<CustomerOverview />} />
          <Route path="scan" element={<CustomerScanQR />} />
          <Route path="history" element={<CustomerHistory />} />
          <Route path="profile" element={<CustomerProfile />} />
        </Routes>
      </Suspense>
    </DashboardLayout>
  );
}
