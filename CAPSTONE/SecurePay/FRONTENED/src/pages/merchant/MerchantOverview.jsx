import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  CheckCircle2,
  Clock,
  QrCode,
  Receipt,
  Store,
  TimerOff,
} from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { fetchMerchantDashboard } from '../../services/dashboardService';
import { markDashboardRendered } from '../../utils/loginPerf';
import { StatCard } from '../../components/ui/StatCard';
import { EmptyState } from '../../components/ui/EmptyState';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { StatGridSkeleton } from '../../components/ui/Skeleton';
import { RoleBadge } from '../../components/ui/StatusBadge';

const STATUS_BADGE = {
  verified: 'bg-[#5F259F]/10 text-[#5F259F] border-[#5F259F]/25',
  completed: 'bg-[#159B72]/10 text-[#159B72] border-[#159B72]/25',
  cancelled: 'bg-slate-100 text-slate-700 border-slate-300',
  pending: 'bg-[#D99A23]/12 text-[#9A6B12] border-[#D99A23]/30',
  expired: 'bg-[#F7F7FA] text-[#697386] border-[#E8E8EF]',
  failed: 'bg-[#DC3545]/10 text-[#DC3545] border-[#DC3545]/25',
  flagged: 'bg-[#DC3545]/10 text-[#DC3545] border-[#DC3545]/25',
};

export function MerchantOverview() {
  const { user } = useAuth();
  const [dashboard, setDashboard] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async ({ forceRefresh = false, signal } = {}) => {
    setLoading(true);
    setError('');
    const t0 =
      typeof performance !== 'undefined' && typeof performance.now === 'function'
        ? performance.now()
        : Date.now();
    try {
      const data = await fetchMerchantDashboard({ forceRefresh, signal });
      const dashboardApiMs =
        (typeof performance !== 'undefined' && typeof performance.now === 'function'
          ? performance.now()
          : Date.now()) - t0;
      setDashboard(data);
      markDashboardRendered('merchant', { dashboardApiMs });
    } catch (err) {
      if (err?.code !== 'REQUEST_ABORTED') {
        setError(err?.message || 'Unable to load merchant workspace.');
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    load({ signal: controller.signal });
    return () => controller.abort();
  }, [load]);

  const account = dashboard?.account || user;
  const merchant = dashboard?.merchant || user?.merchant;
  const stats = dashboard?.stats || { total_qr_requests: 0, verified_transactions: 0 };
  const recentRequests = dashboard?.recent_requests || [];
  const readiness = dashboard?.qr_readiness;
  const signingReady = dashboard
    ? readiness
      ? Boolean(readiness.signing_available)
      : Boolean(dashboard.qr_generation_enabled)
    : true;
  const displayName = account?.full_name || merchant?.merchant_name || 'Merchant';

  const pendingCount =
    typeof stats.pending_requests === 'number'
      ? stats.pending_requests
      : stats.total_qr_requests === 0
      ? 0
      : recentRequests.filter((r) => r.status === 'pending').length;
  const expiredCount =
    typeof stats.expired_requests === 'number'
      ? stats.expired_requests
      : stats.total_qr_requests === 0
      ? 0
      : recentRequests.filter((r) => r.status === 'expired').length;
  const completedCount =
    typeof stats.completed_transactions === 'number'
      ? stats.completed_transactions
      : stats.verified_transactions ?? 0;
  const completedTotalAmount = stats.completed_amount_total;

  return (
    <div className="space-y-6">
      {/* Welcome Card */}
      <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-5">
        <div className="flex items-start sm:items-center gap-4 min-w-0">
          <div className="w-14 h-14 rounded-2xl bg-[#F3EAFE] text-[#5F259F] flex items-center justify-center shrink-0">
            <Store className="w-7 h-7" />
          </div>
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-xl sm:text-2xl font-bold text-[#172033] tracking-tight truncate">
                {displayName}
              </h2>
              <RoleBadge role={account?.role || 'merchant'} compact />
            </div>
            {(merchant?.merchant_name || merchant?.merchant_code) && (
              <div className="flex flex-wrap items-center gap-2 text-xs text-[#697386]">
                {merchant?.merchant_name && merchant.merchant_name !== displayName && (
                  <span className="font-medium text-[#172033] truncate">
                    {merchant.merchant_name}
                  </span>
                )}
                {merchant?.merchant_code && (
                  <span className="font-mono font-semibold text-[#172033] bg-[#F7F7FA] px-2 py-0.5 rounded">
                    {merchant.merchant_code}
                  </span>
                )}
              </div>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 shrink-0">
          <Link
            to="/merchant/generate-qr"
            className="inline-flex items-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-semibold px-4 py-2.5 shadow-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F] focus-visible:ring-offset-2"
          >
            <QrCode className="w-4 h-4" />
            <span>Generate New QR</span>
          </Link>
          <Link
            to="/merchant/requests"
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E8E8EF] bg-white hover:bg-[#F3EAFE]/50 text-[#172033] text-sm font-medium px-4 py-2.5 transition-colors"
          >
            <span>QR Requests</span>
          </Link>
        </div>
      </section>

      <FeedbackBanner
        type="error"
        message={
          error ||
          (dashboard && !signingReady
            ? readiness?.reason ||
              'QR generation is temporarily unavailable. Please contact an administrator.'
            : '')
        }
        onDismiss={error ? () => setError('') : undefined}
        onRetry={error ? () => load({ forceRefresh: true }) : undefined}
        retrying={loading}
      />

      {/* Four Summary Cards */}
      {loading && !dashboard ? (
        <StatGridSkeleton count={4} />
      ) : !dashboard ? (
        <section
          aria-label="Merchant overview unavailable"
          className="bg-white border border-[#DC3545]/30 rounded-2xl shadow-card p-6 text-center space-y-3"
        >
          <p className="text-sm font-semibold text-[#172033]">
            Merchant Overview Unavailable
          </p>
          <p className="text-xs text-[#697386] max-w-md mx-auto">
            Unable to load your merchant metrics right now.
          </p>
          <button
            type="button"
            disabled={loading}
            onClick={() => load({ forceRefresh: true })}
            className="inline-flex items-center gap-2 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-xs font-medium px-4 py-2 transition-colors disabled:opacity-60"
          >
            {loading ? 'Retrying...' : 'Retry Loading Overview'}
          </button>
        </section>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <StatCard
            icon={QrCode}
            label="Total QR Requests"
            value={stats.total_qr_requests}
            caption="All payment QR requests"
            accent="purple"
          />
          <StatCard
            icon={Clock}
            label="Pending Requests"
            value={pendingCount}
            caption="Awaiting customer verification"
            accent="amber"
          />
          <StatCard
            icon={CheckCircle2}
            label="Completed Payments"
            value={completedCount}
            caption={
              completedTotalAmount !== undefined
                ? `Simulated total: INR ${completedTotalAmount}`
                : 'Confirmed simulated payments'
            }
            accent="emerald"
          />
          <StatCard
            icon={TimerOff}
            label="Expired Requests"
            value={expiredCount}
            caption="Expired before verification"
            accent="slate"
          />
        </div>
      )}

      {/* Main Data Table Card */}
      <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card overflow-hidden">
        <div className="px-6 py-4 border-b border-[#E8E8EF] flex items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold text-[#172033]">
              Recent QR Requests
            </h3>
            <p className="text-xs text-[#697386] mt-0.5">
              Latest payment QR requests created for your business.
            </p>
          </div>
          <Link
            to="/merchant/requests"
            className="text-xs font-semibold text-[#5F259F] hover:underline shrink-0"
          >
            View all →
          </Link>
        </div>

        {recentRequests.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-6 py-3 font-semibold">Request ID</th>
                  <th className="px-6 py-3 font-semibold">Amount</th>
                  <th className="px-6 py-3 font-semibold">Status</th>
                  <th className="px-6 py-3 font-semibold">Created At</th>
                  <th className="px-6 py-3 font-semibold">Expiry</th>
                  <th className="px-6 py-3 font-semibold text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E8E8EF]">
                {recentRequests.map((req) => (
                  <tr key={req.id} className="hover:bg-[#F7F7FA]/70">
                    <td className="px-6 py-3.5 font-mono text-xs text-[#172033]">
                      {req.request_id || `#${req.id}`}
                    </td>
                    <td className="px-6 py-3.5 font-semibold text-[#172033]">
                      {req.currency} {req.amount}
                    </td>
                    <td className="px-6 py-3.5">
                      <span
                        className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-semibold border capitalize ${
                          STATUS_BADGE[req.status] || STATUS_BADGE.expired
                        }`}
                      >
                        {req.status}
                      </span>
                    </td>
                    <td className="px-6 py-3.5 text-xs text-[#697386]">
                      {req.created_at ? new Date(req.created_at).toLocaleString() : '—'}
                    </td>
                    <td className="px-6 py-3.5 text-xs text-[#697386]">
                      {req.expires_at ? new Date(req.expires_at).toLocaleString() : '—'}
                    </td>
                    <td className="px-6 py-3.5 text-right">
                      <Link
                        to="/merchant/requests"
                        className="text-xs font-semibold text-[#5F259F] hover:underline"
                      >
                        Inspect
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="p-6">
            <EmptyState
              icon={Receipt}
              title="No QR payment requests yet"
              description="Generate a payment QR code to create your first payment verification request."
              action={
                <Link
                  to="/merchant/generate-qr"
                  className="inline-flex items-center gap-1.5 text-sm font-semibold text-[#5F259F] hover:text-[#4B168C]"
                >
                  <span>Open Generate QR workspace</span>
                  <ArrowRight className="w-4 h-4" />
                </Link>
              }
            />
          </div>
        )}
      </section>
    </div>
  );
}
export default MerchantOverview;
