import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  FileSearch,
  Receipt,
  ShieldAlert,
  ShieldCheck,
  Store,
  UserCog,
  Users,
} from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { fetchAdminOverview } from '../../services/dashboardService';
import { markDashboardRendered } from '../../utils/loginPerf';
import { StatCard } from '../../components/ui/StatCard';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { StatGridSkeleton } from '../../components/ui/Skeleton';
import { AccountStatusBadge, RoleBadge } from '../../components/ui/StatusBadge';

export function AdminOverview() {
  const { user } = useAuth();
  const [stats, setStats] = useState(null);
  const [recentTransactions, setRecentTransactions] = useState([]);
  const [recentActivity, setRecentActivity] = useState([]);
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
      const data = await fetchAdminOverview({ forceRefresh, signal });
      if (!data || !data.stats) {
        throw new Error('Admin overview statistics payload was incomplete.');
      }
      const dashboardApiMs =
        (typeof performance !== 'undefined' && typeof performance.now === 'function'
          ? performance.now()
          : Date.now()) - t0;
      setStats(data.stats);
      setRecentTransactions(
        Array.isArray(data.recent_transactions) ? data.recent_transactions : []
      );
      setRecentActivity(
        Array.isArray(data.recent_activity) ? data.recent_activity : []
      );
      markDashboardRendered('admin', { dashboardApiMs });
    } catch (err) {
      if (err?.code !== 'REQUEST_ABORTED') {
        setError(err?.message || 'Unable to load system overview.');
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

  return (
    <div className="space-y-6">
      {/* Welcome Card */}
      <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-5">
        <div className="flex items-start sm:items-center gap-4 min-w-0">
          {user?.profile_picture ? (
            <img
              src={user.profile_picture}
              alt={user.full_name || 'Admin Avatar'}
              referrerPolicy="no-referrer"
              className="w-14 h-14 rounded-2xl object-cover border border-[#E8E8EF] shrink-0"
            />
          ) : (
            <div className="w-14 h-14 rounded-2xl bg-[#111827] text-white flex items-center justify-center shrink-0">
              <ShieldCheck className="w-7 h-7 text-[#C4B5FD]" />
            </div>
          )}
          <div className="min-w-0 space-y-1">
            <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-[#F3EAFE] text-[#5F259F]">
              Welcome to SecurePay Admin
            </span>
            <h2 className="text-xl sm:text-2xl font-bold text-[#172033] tracking-tight truncate">
              Admin Overview
            </h2>
            <div className="flex flex-wrap items-center gap-2 text-xs text-[#697386]">
              <span>{user?.full_name || 'Administrator'}</span>
              {user?.email && (
                <>
                  <span>·</span>
                  <span className="truncate">{user.email}</span>
                </>
              )}
              <RoleBadge role={user?.role || 'admin'} />
              <AccountStatusBadge isActive={user?.is_active !== false} />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 shrink-0">
          <Link
            to="/admin/users"
            className="inline-flex items-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-semibold px-4 py-2.5 shadow-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F] focus-visible:ring-offset-2"
          >
            <UserCog className="w-4 h-4" />
            <span>Manage Users &amp; Roles</span>
          </Link>
          <Link
            to="/admin/fraud-alerts"
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E8E8EF] bg-white hover:bg-[#F3EAFE]/50 text-[#172033] text-sm font-medium px-4 py-2.5 transition-colors"
          >
            <ShieldAlert className="w-4 h-4 text-[#D99A23]" />
            <span>Fraud Alerts</span>
          </Link>
        </div>
      </section>

      <FeedbackBanner
        type="error"
        message={error}
        onDismiss={() => setError('')}
        onRetry={() => load({ forceRefresh: true })}
        retrying={loading}
      />

      {/* Four Summary Cards */}
      {loading && !stats ? (
        <StatGridSkeleton count={4} />
      ) : !stats ? (
        <section
          aria-label="Admin overview unavailable"
          className="bg-white border border-[#DC3545]/30 rounded-2xl shadow-card p-6 text-center space-y-3"
        >
          <p className="text-sm font-semibold text-[#172033]">
            Admin Statistics Unavailable
          </p>
          <p className="text-xs text-[#697386] max-w-md mx-auto">
            Live database counts could not be retrieved right now. Zero fallback values are intentionally withheld so outages are never mistaken for empty records.
          </p>
          <button
            type="button"
            disabled={loading}
            onClick={() => load({ forceRefresh: true })}
            className="inline-flex items-center gap-2 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-xs font-medium px-4 py-2 transition-colors disabled:opacity-60"
          >
            {loading ? 'Retrying...' : 'Retry Loading Statistics'}
          </button>
        </section>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <StatCard
            icon={Users}
            label="Total Accounts"
            value={stats.users?.total ?? '—'}
            caption={`${stats.users?.active ?? '—'} active`}
            accent="purple"
          />
          <StatCard
            icon={Store}
            label="Active Merchants"
            value={stats.users?.merchants ?? stats.merchants_count ?? '—'}
            caption={`${stats.users?.customers ?? '—'} customer(s)`}
            accent="slate"
          />
          <StatCard
            icon={Receipt}
            label="Total Transactions"
            value={stats.transactions_count ?? '—'}
            caption={`${stats.audit_logs_count ?? '—'} audit log events`}
            accent="emerald"
          />
          <StatCard
            icon={ShieldAlert}
            label="Open Fraud Alerts"
            value={stats.open_fraud_alerts_count ?? '—'}
            caption="Active security monitoring"
            accent="amber"
          />
        </div>
      )}

      {/* Main White Card: Recent Transactions & Governance Telemetry */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card overflow-hidden lg:col-span-2">
          <div className="px-6 py-4 border-b border-[#E8E8EF] flex items-center justify-between gap-3">
            <div>
              <h3 className="text-base font-semibold text-[#172033]">
                Recent Transactions
              </h3>
              <p className="text-xs text-[#697386] mt-0.5">
                {stats
                  ? `${stats.transactions_count ?? 0} QR transaction record(s) stored in Neon PostgreSQL.`
                  : 'System-wide transaction ledger in Neon PostgreSQL.'}
              </p>
            </div>
            <Link
              to="/admin/transactions"
              className="text-xs font-semibold text-[#5F259F] hover:underline shrink-0"
            >
              Open Ledger →
            </Link>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-5 py-3 font-semibold">Transaction ID</th>
                  <th className="px-5 py-3 font-semibold">Merchant</th>
                  <th className="px-5 py-3 font-semibold">Customer</th>
                  <th className="px-5 py-3 font-semibold">Amount</th>
                  <th className="px-5 py-3 font-semibold">Status</th>
                  <th className="px-5 py-3 font-semibold">Date</th>
                </tr>
              </thead>
              <tbody>
                {recentTransactions.length > 0 ? (
                  recentTransactions.map((tx) => (
                    <tr key={tx.id} className="border-t border-[#E8E8EF] hover:bg-[#F7F7FA]/70">
                      <td className="px-5 py-3 font-mono text-xs text-[#172033]">
                        {tx.request_id || `#${tx.id}`}
                      </td>
                      <td className="px-5 py-3 text-xs text-[#172033]">
                        <span className="font-medium block">
                          {tx.merchant_name || 'Merchant'}
                        </span>
                        <span className="font-mono text-[#697386]">
                          {tx.merchant_code || `#${tx.merchant_id}`}
                        </span>
                      </td>
                      <td className="px-5 py-3 text-xs text-[#697386]">
                        {tx.customer_id ? `User #${tx.customer_id}` : '—'}
                      </td>
                      <td className="px-5 py-3 font-semibold text-[#172033]">
                        {tx.currency} {tx.amount}
                      </td>
                      <td className="px-5 py-3 text-xs capitalize font-medium text-[#172033]">
                        {tx.status}
                      </td>
                      <td className="px-5 py-3 text-xs text-[#697386]">
                        {tx.created_at
                          ? new Date(tx.created_at).toLocaleString()
                          : '—'}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={6} className="px-5 py-7 text-center text-xs text-[#697386]">
                      No transactions recorded yet or inspect full history in{' '}
                      <Link
                        to="/admin/transactions"
                        className="font-semibold text-[#5F259F] hover:underline"
                      >
                        Transactions Ledger
                      </Link>
                      .
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 space-y-4">
          <div className="flex items-center gap-2.5">
            <Activity className="w-5 h-5 text-[#159B72]" />
            <h3 className="text-base font-semibold text-[#172033]">
              Governance &amp; Telemetry
            </h3>
          </div>
          <dl className="space-y-2.5 text-sm">
            <div className="flex justify-between py-1.5 border-b border-[#E8E8EF]">
              <dt className="text-[#697386]">Admin Accounts</dt>
              <dd className="font-semibold text-[#172033]">
                {stats?.users?.admins ?? '—'}
              </dd>
            </div>
            <div className="flex justify-between py-1.5 border-b border-[#E8E8EF]">
              <dt className="text-[#697386]">Registered Merchants</dt>
              <dd className="font-semibold text-[#172033]">
                {stats?.merchants_count ?? '—'}
              </dd>
            </div>
            {stats?.transactions_by_status && (
              <>
                <div className="flex justify-between py-1.5 border-b border-[#E8E8EF]">
                  <dt className="text-[#697386]">Pending / Cancelled</dt>
                  <dd className="font-semibold text-[#172033]">
                    {stats.transactions_by_status.pending ?? 0} /{' '}
                    {stats.transactions_by_status.cancelled ?? 0}
                  </dd>
                </div>
                <div className="flex justify-between py-1.5 border-b border-[#E8E8EF]">
                  <dt className="text-[#697386]">Completed (Simulated)</dt>
                  <dd className="font-semibold text-[#159B72]">
                    {stats.transactions_by_status.completed ?? 0}
                  </dd>
                </div>
              </>
            )}
            <div className="flex justify-between py-1.5">
              <dt className="text-[#697386]">Audit Log Events</dt>
              <dd className="font-semibold text-[#172033]">
                {stats?.audit_logs_count ?? '—'}
              </dd>
            </div>
          </dl>
          {recentActivity.length > 0 && (
            <div className="pt-2 border-t border-[#E8E8EF] space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-[#697386]">
                Recent Activity
              </h4>
              <ul className="space-y-1.5 text-xs">
                {recentActivity.slice(0, 4).map((evt) => (
                  <li key={evt.id} className="flex items-center justify-between gap-2 text-[#172033]">
                    <span className="font-mono truncate">{evt.action}</span>
                    <span className="text-[#697386] shrink-0">
                      {evt.created_at ? new Date(evt.created_at).toLocaleTimeString() : '—'}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div className="pt-2 flex flex-wrap gap-3 text-xs font-semibold">
            <Link to="/admin/audit-logs" className="text-[#5F259F] hover:underline inline-flex items-center gap-1">
              <FileSearch className="w-3.5 h-3.5" />
              <span>Audit Logs</span>
            </Link>
            <Link to="/admin/system" className="text-[#5F259F] hover:underline inline-flex items-center gap-1">
              <Activity className="w-3.5 h-3.5" />
              <span>System Health</span>
            </Link>
          </div>
        </section>
      </div>
    </div>
  );
}
export default AdminOverview;
