import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowRight,
  Ban,
  CheckCircle2,
  Receipt,
  ScanLine,
  UserCircle2,
} from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { fetchCustomerDashboard } from '../../services/dashboardService';
import { markDashboardRendered } from '../../utils/loginPerf';
import { StatCard } from '../../components/ui/StatCard';
import { EmptyState } from '../../components/ui/EmptyState';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { StatGridSkeleton } from '../../components/ui/Skeleton';
import { RoleBadge } from '../../components/ui/StatusBadge';

export function CustomerOverview() {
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
      const data = await fetchCustomerDashboard({ forceRefresh, signal });
      const dashboardApiMs =
        (typeof performance !== 'undefined' && typeof performance.now === 'function'
          ? performance.now()
          : Date.now()) - t0;
      setDashboard(data);
      markDashboardRendered('customer', { dashboardApiMs });
    } catch (err) {
      if (err?.code !== 'REQUEST_ABORTED') {
        setError(err?.message || 'Unable to load customer dashboard.');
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
  const stats = dashboard?.stats || { verified_payments_count: 0, login_count: 0 };
  const recentPayments = dashboard?.recent_payments || [];
  const readiness = dashboard?.qr_readiness;
  const stage4Ready = dashboard?.stage4_features_enabled !== false;
  const verificationReady = dashboard
    ? readiness
      ? Boolean(readiness.verification_available) && stage4Ready
      : Boolean(dashboard.qr_verification_enabled)
    : true;
  const displayName = account?.full_name || 'Customer';

  return (
    <div className="space-y-6">
      {/* Large Welcome Card */}
      <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 sm:p-7 flex flex-col md:flex-row md:items-center md:justify-between gap-5">
        <div className="flex items-start sm:items-center gap-4 min-w-0">
          {account?.profile_picture ? (
            <img
              src={account.profile_picture}
              alt={account.full_name || 'Customer Avatar'}
              referrerPolicy="no-referrer"
              className="w-14 h-14 rounded-2xl object-cover border border-[#E8E8EF] shrink-0"
            />
          ) : (
            <div className="w-14 h-14 rounded-2xl bg-[#F3EAFE] text-[#5F259F] flex items-center justify-center shrink-0">
              <UserCircle2 className="w-7 h-7" />
            </div>
          )}
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-xl sm:text-2xl font-bold text-[#172033] tracking-tight truncate">
                {displayName}
              </h2>
              <RoleBadge role={account?.role || 'customer'} compact />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 shrink-0">
          <Link
            to="/customer/scan"
            className="inline-flex items-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-semibold px-4 py-2.5 shadow-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F] focus-visible:ring-offset-2"
          >
            <ScanLine className="w-4 h-4" />
            <span>Scan QR Code</span>
          </Link>
          <Link
            to="/customer/history"
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E8E8EF] bg-white hover:bg-[#F3EAFE]/50 text-[#172033] text-sm font-medium px-4 py-2.5 transition-colors"
          >
            <span>Payment History</span>
          </Link>
        </div>
      </section>

      <FeedbackBanner
        type="error"
        message={
          error ||
          (dashboard && !verificationReady
            ? !stage4Ready
              ? 'Payment confirmation is temporarily unavailable. Please check back shortly.'
              : readiness?.reason ||
                'QR payment verification is temporarily unavailable. Please contact an administrator.'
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
          aria-label="Customer overview unavailable"
          className="bg-white border border-[#DC3545]/30 rounded-2xl shadow-card p-6 text-center space-y-3"
        >
          <p className="text-sm font-semibold text-[#172033]">
            Account Summary Unavailable
          </p>
          <p className="text-xs text-[#697386] max-w-md mx-auto">
            Unable to load your payment summary right now.
          </p>
          <button
            type="button"
            disabled={loading}
            onClick={() => load({ forceRefresh: true })}
            className="inline-flex items-center gap-2 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-xs font-medium px-4 py-2 transition-colors disabled:opacity-60"
          >
            {loading ? 'Retrying...' : 'Retry Loading Summary'}
          </button>
        </section>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <StatCard
            icon={ScanLine}
            label="Total QR Scans"
            value={stats.total_scans_count ?? stats.verified_payments_count}
            caption="Recorded QR verifications"
            accent="purple"
          />
          <StatCard
            icon={Receipt}
            label="Completed Payments"
            value={stats.completed_payments_count ?? stats.verified_payments_count}
            caption={
              stats.completed_amount_total !== undefined
                ? `Simulated total: INR ${stats.completed_amount_total}`
                : 'Completed simulated payments'
            }
            accent="emerald"
          />
          <StatCard
            icon={Ban}
            label="Cancelled Requests"
            value={stats.cancelled_payments_count ?? 0}
            caption="Cancelled before confirmation"
            accent="amber"
          />
          <StatCard
            icon={Activity}
            label="Recent Activity"
            value={stats.login_count}
            caption={`${recentPayments.length} recent payment(s)`}
            accent="slate"
          />
        </div>
      )}

      {/* Main Data Table Card */}
      <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card overflow-hidden">
        <div className="px-6 py-4 border-b border-[#E8E8EF] flex items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold text-[#172033]">
              Recent Verification History
            </h3>
            <p className="text-xs text-[#697386] mt-0.5">
              Verified simulated QR transactions belonging to your account.
            </p>
          </div>
          <Link
            to="/customer/history"
            className="text-xs font-semibold text-[#5F259F] hover:underline shrink-0"
          >
            View all →
          </Link>
        </div>

        {recentPayments.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-6 py-3 font-semibold">Merchant</th>
                  <th className="px-6 py-3 font-semibold">Amount</th>
                  <th className="px-6 py-3 font-semibold">Verification Status</th>
                  <th className="px-6 py-3 font-semibold">Date</th>
                  <th className="px-6 py-3 font-semibold text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E8E8EF]">
                {recentPayments.map((tx) => {
                  const dateVal = tx.completed_at || tx.cancelled_at || tx.verified_at || tx.created_at;
                  const statusMeta =
                    tx.status === 'cancelled'
                      ? {
                          label: 'Cancelled',
                          classes: 'bg-slate-100 text-slate-700 border-slate-300',
                        }
                      : tx.status === 'verified'
                      ? {
                          label: 'QR Verified (Awaiting)',
                          classes: 'bg-[#F3EAFE] text-[#5F259F] border-[#7B3FC6]/30',
                        }
                      : tx.status === 'expired'
                      ? {
                          label: 'Expired',
                          classes: 'bg-slate-100 text-slate-600 border-slate-200',
                        }
                      : {
                          label: 'Completed (Simulated)',
                          classes: 'bg-[#159B72]/10 text-[#159B72] border-[#159B72]/25',
                        };
                  return (
                    <tr key={tx.id} className="hover:bg-[#F7F7FA]/70">
                      <td className="px-6 py-3.5">
                        <span className="font-semibold text-[#172033] block">
                          {tx.merchant_name || 'Merchant'}
                        </span>
                        <span className="font-mono text-xs text-[#697386]">
                          {tx.merchant_code || tx.request_id}
                        </span>
                      </td>
                      <td className="px-6 py-3.5 font-semibold text-[#172033]">
                        {tx.currency} {tx.amount}
                      </td>
                      <td className="px-6 py-3.5">
                        <span
                          className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold border ${statusMeta.classes}`}
                        >
                          <CheckCircle2 className="w-3 h-3" />
                          <span>{statusMeta.label}</span>
                        </span>
                      </td>
                      <td className="px-6 py-3.5 text-xs text-[#697386]">
                        {dateVal ? new Date(dateVal).toLocaleString() : '—'}
                      </td>
                      <td className="px-6 py-3.5 text-right">
                        <Link
                          to="/customer/history"
                          className="text-xs font-semibold text-[#5F259F] hover:underline"
                        >
                          Details
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="p-6">
            <EmptyState
              icon={Receipt}
              title="No simulated payments yet"
              description="Scan or upload a merchant payment QR code to verify details and record a simulated payment."
              action={
                <Link
                  to="/customer/scan"
                  className="inline-flex items-center gap-1.5 text-sm font-semibold text-[#5F259F] hover:text-[#4B168C]"
                >
                  <span>Open Scan QR workspace</span>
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
export default CustomerOverview;
