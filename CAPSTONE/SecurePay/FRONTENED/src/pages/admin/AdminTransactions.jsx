import { Fragment, useCallback, useEffect, useState } from 'react';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Receipt,
  RefreshCw,
  RotateCcw,
  Search,
} from 'lucide-react';
import { fetchAdminTransactions } from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { EmptyState } from '../../components/ui/EmptyState';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { TableSkeleton } from '../../components/ui/Skeleton';

const ADMIN_TX_STATUS = {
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

export function AdminTransactions() {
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
  const [customerIdFilter, setCustomerIdFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
  const [expandedTxId, setExpandedTxId] = useState(null);
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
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
        const res = await fetchAdminTransactions({
          q: debouncedSearch,
          status: statusFilter,
          customerId: customerIdFilter,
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
          setError(err?.message || 'Unable to load transactions.');
        }
      } finally {
        setLoading(false);
      }
    },
    [debouncedSearch, statusFilter, customerIdFilter, dateFrom, dateTo, page]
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
    setCustomerIdFilter('');
    setDateFrom('');
    setDateTo('');
    setPage(1);
  }

  const hasFilters = Boolean(search || statusFilter || customerIdFilter || dateFrom || dateTo || page > 1);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Transactions & QR Ledger"
        description="System-wide QR payment and verification ledger."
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

      {/* Safe Filter Controls */}
      <div
        data-testid="transactions-filter-toolbar"
        className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-4 flex flex-wrap items-end gap-3"
      >
        <div className="w-full sm:flex-[2_1_190px] min-w-0">
          <label
            htmlFor="admin-tx-search"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Search Request ID / Merchant
          </label>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              id="admin-tx-search"
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Request ID or merchant code..."
              className="w-full h-[38px] pl-9 pr-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            />
          </div>
        </div>
        <div className="w-full sm:w-28 sm:flex-none min-w-0">
          <label
            htmlFor="admin-tx-customer"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Customer ID
          </label>
          <input
            id="admin-tx-customer"
            type="number"
            min="1"
            value={customerIdFilter}
            onChange={(e) => {
              setCustomerIdFilter(e.target.value);
              setPage(1);
            }}
            placeholder="All IDs"
            className="w-full h-[38px] px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
          />
        </div>
        <div className="w-full sm:flex-[1_1_145px] min-w-0">
          <label
            htmlFor="admin-tx-status"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Status
          </label>
          <select
            id="admin-tx-status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="w-full h-[38px] px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
          >
            <option value="">All Statuses</option>
            <option value="pending">Pending (Unverified)</option>
            <option value="verified">QR Verified (Awaiting Customer)</option>
            <option value="completed">Completed (Simulated)</option>
            <option value="cancelled">Cancelled</option>
            <option value="expired">Expired</option>
            <option value="failed">Failed / Flagged</option>
          </select>
        </div>
        <div className="w-full sm:flex-[1_1_145px] min-w-0">
          <label
            htmlFor="admin-tx-from"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            From Date
          </label>
          <input
            id="admin-tx-from"
            type="date"
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value);
              setPage(1);
            }}
            className="w-full h-[38px] px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
          />
        </div>
        <div className="w-full sm:flex-[1_1_145px] min-w-0">
          <label
            htmlFor="admin-tx-to"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            To Date
          </label>
          <input
            id="admin-tx-to"
            type="date"
            value={dateTo}
            onChange={(e) => {
              setDateTo(e.target.value);
              setPage(1);
            }}
            className="w-full h-[38px] px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
          />
        </div>
        <button
          type="button"
          disabled={!hasFilters}
          onClick={handleClearFilters}
          aria-label="Clear Filters"
          className="w-full sm:w-auto h-[38px] inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg border border-[#E8E8EF] bg-[#F7F7FA] hover:bg-[#F3EAFE] text-xs font-semibold text-[#172033] transition-colors disabled:opacity-45 shrink-0 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
        >
          <RotateCcw className="w-3.5 h-3.5" />
          <span>Clear Filters</span>
        </button>
      </div>

      <FeedbackBanner
        type="error"
        message={error}
        onDismiss={() => setError('')}
        onRetry={() => load({ forceRefresh: true })}
        retrying={loading}
      />

      {loading && !hasLoaded ? (
        <TableSkeleton rows={5} />
      ) : data.items.length === 0 ? (
        <EmptyState
          icon={Receipt}
          title="No transactions recorded"
          description={
            hasFilters
              ? 'No transactions match the selected filter criteria.'
              : 'Transactions will populate as merchants issue signed QRs and customers act on them.'
          }
        />
      ) : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl shadow-card overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-5 py-3 font-semibold">Transaction ID</th>
                  <th className="px-5 py-3 font-semibold">Merchant</th>
                  <th className="px-5 py-3 font-semibold">Customer</th>
                  <th className="px-5 py-3 font-semibold">Amount</th>
                  <th className="px-5 py-3 font-semibold">Status</th>
                  <th className="px-5 py-3 font-semibold">Date</th>
                  <th className="px-5 py-3 font-semibold text-right">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((tx) => {
                  const statusMeta = ADMIN_TX_STATUS[tx.status] || {
                    label: tx.status || 'Unknown',
                    classes: 'bg-slate-100 text-slate-700 border-slate-200',
                  };
                  const isExpanded = expandedTxId === tx.id;
                  return (
                    <Fragment key={tx.id}>
                      <tr>
                        <td className="px-5 py-3.5 font-mono text-xs text-slate-700">
                          {tx.request_id || `#${tx.id}`}
                        </td>
                        <td className="px-5 py-3.5 text-xs text-slate-700">
                          {tx.merchant_code || tx.merchant_id}
                        </td>
                        <td className="px-5 py-3.5 font-mono text-xs text-slate-600">
                          {tx.customer_id ? `User #${tx.customer_id}` : '—'}
                        </td>
                        <td className="px-5 py-3.5 font-medium text-slate-900">
                          {tx.currency} {tx.amount}
                        </td>
                        <td className="px-5 py-3.5">
                          <span
                            className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-semibold border ${statusMeta.classes}`}
                          >
                            {statusMeta.label}
                          </span>
                        </td>
                        <td className="px-5 py-3.5 text-xs text-slate-500">
                          {tx.completed_at
                            ? `Completed: ${new Date(tx.completed_at).toLocaleString()}`
                            : tx.cancelled_at
                            ? `Cancelled: ${new Date(tx.cancelled_at).toLocaleString()}`
                            : tx.verified_at
                            ? `Verified: ${new Date(tx.verified_at).toLocaleString()}`
                            : tx.created_at
                            ? `Created: ${new Date(tx.created_at).toLocaleString()}`
                            : '—'}
                        </td>
                        <td className="px-5 py-3.5 text-right">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedTxId(isExpanded ? null : tx.id)
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-[#5F259F] hover:bg-[#F3EAFE]/50"
                          >
                            <span>{isExpanded ? 'Hide' : 'Inspect'}</span>
                            {isExpanded ? (
                              <ChevronUp className="w-3.5 h-3.5" />
                            ) : (
                              <ChevronDown className="w-3.5 h-3.5" />
                            )}
                          </button>
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr key={`${tx.id}-details`} className="bg-[#F7F7FA]/80">
                          <td colSpan={7} className="px-5 py-4 text-xs">
                            <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                              <div>
                                <dt className="text-[#697386]">Merchant Name</dt>
                                <dd className="font-semibold text-[#172033]">
                                  {tx.merchant_name || '—'} ({tx.merchant_code || `#${tx.merchant_id}`})
                                </dd>
                              </div>
                              <div>
                                <dt className="text-[#697386]">Description</dt>
                                <dd className="font-medium text-[#172033]">
                                  {tx.description || '—'}
                                </dd>
                              </div>
                              <div>
                                <dt className="text-[#697386]">Issued / Expires</dt>
                                <dd className="text-[#172033]">
                                  {tx.created_at ? new Date(tx.created_at).toLocaleString() : '—'}
                                  {' → '}
                                  {tx.expires_at ? new Date(tx.expires_at).toLocaleString() : '—'}
                                </dd>
                              </div>
                              <div>
                                <dt className="text-[#697386]">Lifecycle Timestamps</dt>
                                <dd className="text-[#172033]">
                                  {tx.verified_at ? `Verified: ${new Date(tx.verified_at).toLocaleString()}` : 'Not verified'}
                                  {tx.completed_at ? ` · Paid: ${new Date(tx.completed_at).toLocaleString()}` : ''}
                                  {tx.cancelled_at ? ` · Cancelled: ${new Date(tx.cancelled_at).toLocaleString()}` : ''}
                                </dd>
                              </div>
                            </dl>
                          </td>
                        </tr>
                      )}
                    </Fragment>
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
export default AdminTransactions;
