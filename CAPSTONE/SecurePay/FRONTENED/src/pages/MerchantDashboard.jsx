import { Suspense, lazy } from 'react';
import { Route, Routes } from 'react-router-dom';
import { DashboardLayout } from '../layouts/DashboardLayout';
import { PageSkeleton } from '../components/ui/Skeleton';

const MerchantOverview = lazy(() => import('./merchant/MerchantOverview'));
const MerchantGenerateQR = lazy(() => import('./merchant/MerchantGenerateQR'));
const MerchantRequests = lazy(() => import('./merchant/MerchantRequests'));
const MerchantProfile = lazy(() => import('./merchant/MerchantProfile'));

export function MerchantDashboard() {
  return (
    <DashboardLayout
      title="Merchant Dashboard"
      subtitle="Signed QR payment request and merchant management workspace"
    >
      <Suspense fallback={<PageSkeleton />}>
        <Routes>
          <Route index element={<MerchantOverview />} />
          <Route path="generate-qr" element={<MerchantGenerateQR />} />
          <Route
            path="requests"
            element={
              <MerchantRequests
                key="all-requests"
                title="QR Requests"
                description="All signed QR payment requests created by your merchant profile across lifecycle states."
                allowStatusFilter
              />
            }
          />
          <Route
            path="transactions"
            element={
              <MerchantRequests
                key="verified-transactions"
                title="Verified Transactions"
                description="Completed simulated QR payments confirmed for your merchant profile (pending and unconfirmed requests excluded)."
                fixedStatus="completed"
              />
            }
          />
          <Route path="profile" element={<MerchantProfile />} />
        </Routes>
      </Suspense>
    </DashboardLayout>
  );
}
export default MerchantDashboard;
