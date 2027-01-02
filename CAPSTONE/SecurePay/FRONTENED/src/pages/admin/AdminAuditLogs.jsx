import { useCallback, useEffect, useState } from 'react';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  FileSearch,
  RefreshCw,
  RotateCcw,
  Search,
} from 'lucide-react';
import { fetchAdminAuditLogs } from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { EmptyState } from '../../components/ui/EmptyState';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { TableSkeleton } from '../../components/ui/Skeleton';

function formatSummaryPairs(details) {
  if (!details || typeof details !== 'object') {
    return [];
  }
  return Object.entries(details).map(([key, value]) => ({
    key,
    value:
      value === null || value === undefined
        ? '—'
        : typeof value === 'object'
        ? JSON.stringify(value)
        : String(value),
  }));
}

export function AdminAuditLogs() {
  const [data, setData] = useState({
    items: [],
    total: 0,
    page: 1,
    per_page: 15,
    total_pages: 1,
  });
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [actionFilter, setActionFilter] = useState('');
  const [actorId, setActorId] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
  const [expandedIds, setExpandedIds] = useState(() => new Set());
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
        const res = await fetchAdminAuditLogs({
          q: debouncedSearch,
          action: actionFilter,
          userId: actorId,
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
          setError(err?.message || 'Unable to load audit logs.');
        }
      } finally {
        setLoading(false);
      }
    },
    [debouncedSearch, actionFilter, actorId, dateFrom, dateTo, page]
  );

  useEffect(() => {
    const controller = new AbortController();
    load({ signal: controller.signal });
    return () => controller.abort();
  }, [load]);

  function handleClearFilters() {
    setSearch('');
    setDebouncedSearch('');
    setActionFilter('');
    setActorId('');
    setDateFrom('');
    setDateTo('');
    setPage(1);
  }

  function toggleExpanded(id) {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }

  const hasFilters = Boolean(
    search || actionFilter || actorId || dateFrom || dateTo || page > 1
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Audit Logs"
        description="Security audit trail preserving role changes, QR activity, and payment actions."
        badge={`${data.total} Events`}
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

      {/* Safe Read-Only Filter Bar */}
      <div
        data-testid="audit-logs-filter-toolbar"
        className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-4 flex flex-wrap items-end gap-3"
      >
        <div className="w-full sm:flex-[2_1_190px] min-w-0">
          <label
            htmlFor="audit-search"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Search Action / Details
          </label>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              id="audit-search"
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Search action or details..."
              className="w-full h-[38px] pl-9 pr-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            />
          </div>
        </div>
        <div className="w-full sm:flex-[1_1_145px] min-w-0">
          <label
            htmlFor="audit-action-filter"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Event Type
          </label>
          <select
            id="audit-action-filter"
            value={actionFilter}
            onChange={(e) => {
              setActionFilter(e.target.value);
              setPage(1);
            }}
            className="w-full h-[38px] px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
          >
            <option value="">All Events</option>
            <option value="merchant.qr_created">merchant.qr_created</option>
            <option value="merchant.qr_cancelled">merchant.qr_cancelled</option>
            <option value="merchant.profile_updated">merchant.profile_updated</option>
            <option value="customer.qr_verified">customer.qr_verified</option>
            <option value="customer.payment_completed">customer.payment_completed</option>
            <option value="customer.payment_cancelled">customer.payment_cancelled</option>
            <option value="customer.payment_hidden_from_view">
              customer.payment_hidden_from_view
            </option>
            <option value="admin.fraud_alert_updated">admin.fraud_alert_updated</option>
          </select>
        </div>
        <div className="w-full sm:w-28 sm:flex-none min-w-0">
          <label
            htmlFor="audit-actor-id"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Actor User ID
          </label>
          <input
            id="audit-actor-id"
            type="number"
            min="1"
            value={actorId}
            onChange={(e) => {
              setActorId(e.target.value);
              setPage(1);
            }}
            placeholder="Any"
            className="w-full h-[38px] px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
          />
        </div>
        <div className="w-full sm:flex-[1_1_145px] min-w-0">
          <label
            htmlFor="audit-date-from"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            From Date
          </label>
          <input
            id="audit-date-from"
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
            htmlFor="audit-date-to"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            To Date
          </label>
          <input
            id="audit-date-to"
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
          icon={FileSearch}
          title="No audit events found"
          description={
            hasFilters
              ? 'No audit events match the selected filter criteria.'
              : 'Role conversions, QR events, and security actions will appear here automatically.'
          }
        />
      ) : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl shadow-card overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-sm text-left table-fixed min-w-[640px]">
                <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                  <tr>
                    <th className="w-44 px-5 py-3 font-semibold">Action</th>
                    <th className="w-24 px-4 py-3 font-semibold">Actor ID</th>
                    <th className="px-5 py-3 font-semibold">Details</th>
                    <th className="w-44 px-5 py-3 font-semibold">Timestamp</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 align-top">
                  {data.items.map((log) => {
                    const isExpanded = expandedIds.has(log.id);
                    const pairs = formatSummaryPairs(log.details);
                    const rawJson = log.details
                      ? JSON.stringify(log.details, null, 2)
                      : null;

                    return (
                      <tr key={log.id} className="hover:bg-slate-50/60">
                        <td className="px-5 py-3.5 font-mono text-xs font-semibold text-slate-900 break-words">
                          {log.action}
                        </td>
                        <td className="px-4 py-3.5 text-slate-600 font-mono text-xs">
                          {log.user_id ?? 'System'}
                        </td>
                        <td className="px-5 py-3.5 text-xs text-slate-600 min-w-0">
                          {pairs.length > 0 ? (
                            <div className="space-y-2">
                              <div className="flex flex-wrap gap-1.5">
                                {pairs.slice(0, 4).map(({ key, value }) => (
                                  <span
                                    key={key}
                                    className="inline-flex items-baseline gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[11px] text-slate-700 max-w-full break-all"
                                  >
                                    <span className="font-semibold text-slate-500">
                                      {key}:
                                    </span>
                                    <span className="font-mono break-all">
                                      {value}
                                    </span>
                                  </span>
                                ))}
                                {pairs.length > 4 && !isExpanded && (
                                  <span className="text-[11px] text-slate-500 self-center">
                                    +{pairs.length - 4} more
                                  </span>
                                )}
                              </div>
                              <div>
                                <button
                                  type="button"
                                  aria-expanded={isExpanded}
                                  onClick={() => toggleExpanded(log.id)}
                                  className="inline-flex items-center gap-1 text-[11px] font-medium text-[#5F259F] hover:text-[#4B168C]"
                                >
                                  {isExpanded ? (
                                    <>
                                      <ChevronUp className="w-3.5 h-3.5" />
                                      <span>Hide Details</span>
                                    </>
                                  ) : (
                                    <>
                                      <ChevronDown className="w-3.5 h-3.5" />
                                      <span>View Details</span>
                                    </>
                                  )}
                                </button>
                              </div>
                              {isExpanded && rawJson && (
                                <pre className="max-h-52 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-2.5 font-mono text-[11px] text-slate-700 whitespace-pre-wrap break-all">
                                  {rawJson}
                                </pre>
                              )}
                            </div>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className="px-5 py-3.5 text-xs text-slate-500">
                          {log.created_at
                            ? new Date(log.created_at).toLocaleString()
                            : '—'}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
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
export default AdminAuditLogs;
