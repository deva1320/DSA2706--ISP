import { useCallback, useEffect, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  EyeOff,
  Receipt,
  RefreshCw,
  RotateCcw,
  Search,
} from 'lucide-react';
import {
  fetchCustomerPayments,
  hideCustomerPayment,
} from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { EmptyState } from '../../components/ui/EmptyState';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { TableSkeleton } from '../../components/ui/Skeleton';

const CUSTOMER_STATUS_BADGE = {
  completed: {
    label: 'Completed (Simulated)',
    classes: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  },
  cancelled: {
    label: 'Cancelled',
    classes: 'bg-amber-50 text-amber-800 border-amber-200',
  },
  verified: {
    label: 'QR Verified (Awaiting)',
    classes: 'bg-[#F3EAFE] text-[#5F259F] border-[#7B3FC6]/30',
  },
  expired: {
    label: 'Expired',
    classes: 'bg-slate-100 text-slate-600 border-slate-200',
  },
};

export function CustomerHistory() {
  const [data, setData] = useState({
    items: [],
    total: 0,
    page: 1,
    per_page: 15,
    total_pages: 1,
  });
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [hidingId, setHidingId] = useState(null);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    if (!search) {
      setDebouncedSearch('');
      return undefined;
    }
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  const load = useCallback(
    async ({ forceRefresh = false, signal } = {}) => {
      setLoading(true);
      setError('');
      try {
        const res = await fetchCustomerPayments({
          q: debouncedSearch,
          status: statusFilter,
          dateFrom,
          dateTo,
          page,
          perPage: 15,
          forceRefresh,
          signal,
        });
        setData({
          items: res.items || [],
          total: res.total ?? (res.items || []).length,
          page: res.page || page,
          per_page: res.per_page || 15,
          total_pages: res.total_pages || 1,
        });
        setHasLoaded(true);
      } catch (err) {
        if (err?.code !== 'REQUEST_ABORTED') {
          setError(err?.message || 'Failed to load payment history.');
        }
      } finally {
        setLoading(false);
      }
    },
    [debouncedSearch, statusFilter, dateFrom, dateTo, page]
  );

  useEffect(() => {
    const controller = new AbortController();
    load({ signal: controller.signal });
    return () => controller.abort();
  }, [load]);

  function handleClearFilters() {
    setSearch('');
    setDebouncedSearch('');
    setStatusFilter('');
    setDateFrom('');
    setDateTo('');
    setPage(1);
  }

  async function handleHideFromMyHistory(txId) {
    if (hidingId) return;
    setHidingId(txId);
    setError('');
    setFeedback('');
    try {
      await hideCustomerPayment(txId);
      setFeedback(
        'Hidden from your personal display. Official merchant, admin, and audit records remain intact.'
      );
      await load({ forceRefresh: true });
    } catch (err) {
      setError(err?.message || 'Unable to hide payment item right now.');
    } finally {
      setHidingId(null);
    }
  }

  const hasFilters = Boolean(search || statusFilter || dateFrom || dateTo || page > 1);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Payment History"
        description="Simulated payment completions and cancellations linked to your account."
        badge={`${data.total} Records`}
        action={
          <button
            type="button"
            disabled={loading}
            onClick={() => load({ forceRefresh: true })}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 active:scale-[0.99] text-slate-700 text-sm font-medium px-3.5 py-2 transition-all disabled:opacity-60"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            <span>{loading && hasLoaded ? 'Refreshing...' : 'Refresh'}</span>
          </button>
        }
      />

      {/* Safe Search & Filter Bar */}
      <div className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
        <div className="lg:col-span-2">
          <label
            htmlFor="cust-history-search"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Search Request / Merchant
          </label>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              id="cust-history-search"
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Request ID or merchant..."
              className="w-full pl-9 pr-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            />
          </div>
        </div>
        <div>
          <label
            htmlFor="cust-history-status"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Outcome Status
          </label>
          <select
            id="cust-history-status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="w-full px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033]"
          >
            <option value="">All Outcomes</option>
            <option value="completed">Completed (Simulated)</option>
            <option value="verified">QR Verified (Awaiting)</option>
            <option value="cancelled">Cancelled</option>
            <option value="expired">Expired</option>
          </select>
        </div>
        <div>
          <label
            htmlFor="cust-history-from"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            From Date
          </label>
          <input
            id="cust-history-from"
            type="date"
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value);
              setPage(1);
            }}
            className="w-full px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033]"
          />
        </div>
        <div className="flex items-end gap-2">
          <div className="flex-1">
            <label
              htmlFor="cust-history-to"
              className="block text-xs font-medium text-[#697386] mb-1"
            >
              To Date
            </label>
            <input
              id="cust-history-to"
              type="date"
              value={dateTo}
              onChange={(e) => {
                setDateTo(e.target.value);
                setPage(1);
              }}
              className="w-full px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033]"
            />
          </div>
          <button
            type="button"
            disabled={!hasFilters}
            onClick={handleClearFilters}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-[#E8E8EF] bg-[#F7F7FA] hover:bg-[#F3EAFE] text-xs font-semibold text-[#172033] disabled:opacity-45 shrink-0"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>Clear Filters</span>
          </button>
        </div>
      </div>

      <FeedbackBanner
        type="success"
        message={feedback}
        onDismiss={() => setFeedback('')}
      />
      <FeedbackBanner
        type="error"
        message={error}
        onDismiss={() => setError('')}
        onRetry={() => load({ forceRefresh: true })}
        retrying={loading}
      />

      {loading && !hasLoaded ? (
        <TableSkeleton rows={4} />
      ) : data.items.length === 0 ? (
        <EmptyState
          icon={Receipt}
          title="No payment records found"
          description={
            hasFilters
              ? 'No customer payment records match the current filters.'
              : 'Your completed or cancelled QR payment records will appear here after confirmation.'
          }
        />
      ) : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl shadow-card overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-5 py-3 font-semibold">Merchant</th>
                  <th className="px-5 py-3 font-semibold">Request ID</th>
                  <th className="px-5 py-3 font-semibold">Amount</th>
                  <th className="px-5 py-3 font-semibold">Status</th>
                  <th className="px-5 py-3 font-semibold">Timestamp</th>
                  <th className="px-5 py-3 font-semibold text-right">View Control</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((item) => {
                  const badge = CUSTOMER_STATUS_BADGE[item.status] || {
                    label: item.status || 'Unknown',
                    classes: 'bg-slate-100 text-slate-700 border-slate-200',
                  };
                  const timestamp =
                    item.completed_at ||
                    item.cancelled_at ||
                    item.verified_at ||
                    item.expires_at ||
                    item.created_at;
                  const canHide =
                    item.status === 'completed' ||
                    item.status === 'cancelled' ||
                    item.status === 'verified';
                  return (
                    <tr key={item.id}>
                      <td className="px-5 py-3.5">
                        <span className="font-medium text-slate-900 block">
                          {item.merchant_name || 'Merchant'}
                        </span>
                        <span className="font-mono text-xs text-slate-500">
                          {item.merchant_code || '—'}
                        </span>
                      </td>
                      <td className="px-5 py-3.5 font-mono text-xs text-slate-700">
                        {item.request_id || `#${item.id}`}
                      </td>
                      <td className="px-5 py-3.5 font-semibold text-slate-900">
                        {item.currency} {item.amount}
                      </td>
                      <td className="px-5 py-3.5">
                        <span
                          className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-semibold border ${badge.classes}`}
                        >
                          {badge.label}
                        </span>
                      </td>
                      <td className="px-5 py-3.5 text-slate-500 text-xs">
                        {timestamp ? new Date(timestamp).toLocaleString() : '—'}
                      </td>
                      <td className="px-5 py-3.5 text-right">
                        {canHide ? (
                          <button
                            type="button"
                            disabled={hidingId === item.id}
                            onClick={() => handleHideFromMyHistory(item.id)}
                            title="Hides from your personal view without deleting official records"
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
                          >
                            <EyeOff className="w-3.5 h-3.5" />
                            <span>
                              {hidingId === item.id ? 'Hiding...' : 'Hide from My History'}
                            </span>
                          </button>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {data.total_pages > 1 && (
            <div className="flex items-center justify-between bg-white border border-slate-200 rounded-xl px-4 py-3 text-sm">
              <span className="text-slate-600">
                Page {data.page} of {data.total_pages}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={data.page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-slate-700 disabled:opacity-40"
                >
                  <ChevronLeft className="w-4 h-4" />
                  <span>Previous</span>
                </button>
                <button
                  type="button"
                  disabled={data.page >= data.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-slate-700 disabled:opacity-40"
                >
                  <span>Next</span>
                  <ChevronRight className="w-4 h-4" />
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
export default CustomerHistory;
