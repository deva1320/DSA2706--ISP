import { useCallback, useEffect, useState } from 'react';
import {
  Ban,
  ChevronLeft,
  ChevronRight,
  Receipt,
  RefreshCw,
  RotateCcw,
  Search,
} from 'lucide-react';
import {
  cancelMerchantPendingRequest,
  fetchMerchantRequests,
} from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { EmptyState } from '../../components/ui/EmptyState';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { TableSkeleton } from '../../components/ui/Skeleton';

const TX_STATUS_BADGE = {
  completed: {
    label: 'Completed (Simulated)',
    classes: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  },
  verified: {
    label: 'QR Verified (Awaiting Customer)',
    classes: 'bg-[#F3EAFE] text-[#5F259F] border-[#7B3FC6]/30',
  },
  cancelled: {
    label: 'Cancelled',
    classes: 'bg-amber-50 text-amber-800 border-amber-200',
  },
  pending: {
    label: 'Pending (Unverified)',
    classes: 'bg-amber-50 text-amber-800 border-amber-200',
  },
  expired: {
    label: 'Expired',
    classes: 'bg-slate-100 text-slate-600 border-slate-200',
  },
  failed: {
    label: 'Failed',
    classes: 'bg-rose-50 text-rose-700 border-rose-200',
  },
  flagged: {
    label: 'Flagged',
    classes: 'bg-rose-100 text-rose-800 border-rose-200',
  },
};

export function MerchantRequests({
  title = 'QR Requests',
  description = 'All signed payment QR requests created by your merchant account.',
  fixedStatus = '',
  allowStatusFilter = false,
}) {
  const [data, setData] = useState({
    items: [],
    total: 0,
    page: 1,
    per_page: 15,
    total_pages: 1,
  });
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState(fixedStatus || '');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [cancellingId, setCancellingId] = useState('');
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');

  const effectiveStatus = fixedStatus || statusFilter;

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
        const res = await fetchMerchantRequests({
          q: debouncedSearch,
          status: effectiveStatus,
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
          setError(err?.message || 'Unable to load merchant requests.');
        }
      } finally {
        setLoading(false);
      }
    },
    [debouncedSearch, effectiveStatus, dateFrom, dateTo, page]
  );

  useEffect(() => {
    const controller = new AbortController();
    load({ signal: controller.signal });
    return () => controller.abort();
  }, [load]);

  function handleClearFilters() {
    setSearch('');
    setDebouncedSearch('');
    if (!fixedStatus) {
      setStatusFilter('');
    }
    setDateFrom('');
    setDateTo('');
    setPage(1);
  }

  async function handleCancelPending(requestId) {
    if (cancellingId) return;
    setCancellingId(requestId);
    setError('');
    setFeedback('');
    try {
      const res = await cancelMerchantPendingRequest(requestId);
      setFeedback(res?.message || `Pending request ${requestId} cancelled.`);
      await load({ forceRefresh: true });
    } catch (err) {
      setError(err?.message || 'Unable to cancel pending QR request.');
    } finally {
      setCancellingId('');
    }
  }

  const badgeLabel =
    fixedStatus === 'completed' || fixedStatus === 'verified'
      ? `${data.total} Completed`
      : effectiveStatus
      ? `${data.total} Matching`
      : `${data.total} Requests`;

  const hasFilters = Boolean(
    search || (!fixedStatus && statusFilter) || dateFrom || dateTo || page > 1
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title={title}
        description={description}
        badge={badgeLabel}
        action={
          <div className="flex flex-wrap items-center gap-2">
            {allowStatusFilter && !fixedStatus && (
              <select
                aria-label="Filter merchant requests by status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setPage(1);
                }}
                className="px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white text-slate-800"
              >
                <option value="">All Statuses</option>
                <option value="pending">Pending (Unverified)</option>
                <option value="verified">QR Verified (Awaiting Customer)</option>
                <option value="completed">Completed (Simulated)</option>
                <option value="cancelled">Cancelled</option>
                <option value="expired">Expired</option>
                <option value="failed">Failed / Flagged</option>
              </select>
            )}
            <button
              type="button"
              disabled={loading}
              onClick={() => load({ forceRefresh: true })}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 active:scale-[0.99] text-slate-700 text-sm font-medium px-3.5 py-2 transition-all disabled:opacity-60"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
              <span>{loading && hasLoaded ? 'Refreshing...' : 'Refresh'}</span>
            </button>
          </div>
        }
      />

      {/* Safe Search & Date Filter Controls */}
      <div className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 items-end">
        <div>
          <label
            htmlFor="merch-req-search"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Search Request / Description
          </label>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              id="merch-req-search"
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Request ID or description..."
              className="w-full pl-9 pr-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033]"
            />
          </div>
        </div>
        <div>
          <label
            htmlFor="merch-req-from"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            From Date
          </label>
          <input
            id="merch-req-from"
            type="date"
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value);
              setPage(1);
            }}
            className="w-full px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033]"
          />
        </div>
        <div>
          <label
            htmlFor="merch-req-to"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            To Date
          </label>
          <input
            id="merch-req-to"
            type="date"
            value={dateTo}
            onChange={(e) => {
              setDateTo(e.target.value);
              setPage(1);
            }}
            className="w-full px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033]"
          />
        </div>
        <div className="flex items-end">
          <button
            type="button"
            disabled={!hasFilters}
            onClick={handleClearFilters}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-[#E8E8EF] bg-[#F7F7FA] hover:bg-[#F3EAFE] text-xs font-semibold text-[#172033] disabled:opacity-45"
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
          title={
            fixedStatus === 'completed' || fixedStatus === 'verified'
              ? 'No completed simulated transactions yet'
              : 'No matching QR requests'
          }
          description={
            fixedStatus === 'completed' || fixedStatus === 'verified'
              ? 'Completed payments appear here once a customer scans, verifies, and confirms Pay.'
              : 'Your merchant account currently has no matching QR payment requests.'
          }
        />
      ) : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl shadow-card overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-5 py-3 font-semibold">Request ID</th>
                  <th className="px-5 py-3 font-semibold">Amount</th>
                  <th className="px-5 py-3 font-semibold">Status</th>
                  <th className="px-5 py-3 font-semibold">Outcome Time</th>
                  <th className="px-5 py-3 font-semibold">Expires</th>
                  {allowStatusFilter && (
                    <th className="px-5 py-3 font-semibold text-right">Action</th>
                  )}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((item) => {
                  const statusMeta = TX_STATUS_BADGE[item.status] || {
                    label: item.status || 'Unknown',
                    classes: 'bg-slate-100 text-slate-700 border-slate-200',
                  };
                  const outcomeTime =
                    item.completed_at || item.cancelled_at || item.verified_at;
                  return (
                    <tr key={item.id}>
                      <td className="px-5 py-3.5">
                        <span className="font-mono text-xs text-slate-700 block">
                          {item.request_id || `#${item.id}`}
                        </span>
                        {item.merchant_code && (
                          <span className="font-mono text-[11px] text-slate-500">
                            {item.merchant_code}
                          </span>
                        )}
                      </td>
                      <td className="px-5 py-3.5 font-semibold text-slate-900">
                        {item.currency} {item.amount}
                      </td>
                      <td className="px-5 py-3.5">
                        <span
                          className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-semibold border ${statusMeta.classes}`}
                        >
                          {statusMeta.label}
                        </span>
                      </td>
                      <td className="px-5 py-3.5 text-slate-600 text-xs">
                        {outcomeTime ? new Date(outcomeTime).toLocaleString() : '—'}
                      </td>
                      <td className="px-5 py-3.5 text-slate-500 text-xs">
                        {item.expires_at
                          ? new Date(item.expires_at).toLocaleString()
                          : '—'}
                      </td>
                      {allowStatusFilter && (
                        <td className="px-5 py-3.5 text-right">
                          {item.status === 'pending' && item.request_id ? (
                            <button
                              type="button"
                              disabled={cancellingId === item.request_id}
                              onClick={() => handleCancelPending(item.request_id)}
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-700 px-2.5 py-1 text-xs font-medium disabled:opacity-50"
                            >
                              <Ban className="w-3 h-3" />
                              <span>
                                {cancellingId === item.request_id
                                  ? 'Cancelling...'
                                  : 'Cancel Request'}
                              </span>
                            </button>
                          ) : (
                            <span className="text-xs text-slate-400">—</span>
                          )}
                        </td>
                      )}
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
export default MerchantRequests;
