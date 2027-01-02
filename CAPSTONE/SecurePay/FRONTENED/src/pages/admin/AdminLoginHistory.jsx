import { useCallback, useEffect, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  History,
  RefreshCw,
  RotateCcw,
  Search,
} from 'lucide-react';
import { fetchAdminLoginHistory } from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { EmptyState } from '../../components/ui/EmptyState';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { TableSkeleton } from '../../components/ui/Skeleton';

const EVENT_BADGE = {
  login_success: 'bg-[#159B72]/10 text-[#159B72] border-[#159B72]/25',
  login_failure: 'bg-[#DC3545]/10 text-[#DC3545] border-[#DC3545]/25',
  logout: 'bg-slate-100 text-slate-700 border-slate-200',
  session_revoked: 'bg-[#D99A23]/12 text-[#9A6B12] border-[#D99A23]/30',
};

export function AdminLoginHistory() {
  const [data, setData] = useState({
    items: [],
    total: 0,
    page: 1,
    per_page: 15,
    total_pages: 1,
  });
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [eventFilter, setEventFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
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
        const res = await fetchAdminLoginHistory({
          q: debouncedSearch,
          eventType: eventFilter,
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
          setError(err?.message || 'Unable to load login history.');
        }
      } finally {
        setLoading(false);
      }
    },
    [debouncedSearch, eventFilter, dateFrom, dateTo, page]
  );

  useEffect(() => {
    const controller = new AbortController();
    load({ signal: controller.signal });
    return () => controller.abort();
  }, [load]);

  function handleClearFilters() {
    setSearch('');
    setDebouncedSearch('');
    setEventFilter('');
    setDateFrom('');
    setDateTo('');
    setPage(1);
  }

  const hasFilters = Boolean(search || eventFilter || dateFrom || dateTo || page > 1);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Login History"
        description="Account sign-in, logout, and session revocation events across SecurePay."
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

      <div
        data-testid="login-history-filter-toolbar"
        className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-4 flex flex-wrap items-end gap-3"
      >
        <div className="w-full sm:flex-[2_1_220px] min-w-0">
          <label
            htmlFor="login-history-search"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Search Email / Event / Failure Code
          </label>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              id="login-history-search"
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Email, event, or failure code..."
              className="w-full h-[38px] pl-9 pr-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            />
          </div>
        </div>
        <div className="w-full sm:flex-[1_1_150px] min-w-0">
          <label
            htmlFor="login-history-event"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            Event Type
          </label>
          <select
            id="login-history-event"
            value={eventFilter}
            onChange={(e) => {
              setEventFilter(e.target.value);
              setPage(1);
            }}
            className="w-full h-[38px] px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
          >
            <option value="">All Events</option>
            <option value="login_success">Login Success</option>
            <option value="login_failure">Login Failure</option>
            <option value="logout">Logout</option>
            <option value="session_revoked">Session Revoked</option>
          </select>
        </div>
        <div className="w-full sm:flex-[1_1_145px] min-w-0">
          <label
            htmlFor="login-history-from"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            From Date
          </label>
          <input
            id="login-history-from"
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
            htmlFor="login-history-to"
            className="block text-xs font-medium text-[#697386] mb-1"
          >
            To Date
          </label>
          <input
            id="login-history-to"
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
          icon={History}
          title="No login events recorded"
          description={
            hasFilters
              ? 'No authentication events match the selected filters.'
              : 'Google OAuth sign-in, logout, and session revocation events will appear here.'
          }
        />
      ) : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl shadow-card overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-5 py-3 font-semibold">Event</th>
                  <th className="px-5 py-3 font-semibold">User</th>
                  <th className="px-5 py-3 font-semibold">Failure Code</th>
                  <th className="px-5 py-3 font-semibold">IP Address</th>
                  <th className="px-5 py-3 font-semibold">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-50/70">
                    <td className="px-5 py-3.5">
                      <span
                        className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
                          EVENT_BADGE[item.event_type] || 'bg-slate-100 text-slate-700 border-slate-200'
                        }`}
                      >
                        {item.event_type}
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-xs">
                      <span className="font-medium text-slate-900 block">
                        {item.user_email || (item.user_id ? `User #${item.user_id}` : 'Anonymous')}
                      </span>
                      {item.user_name && (
                        <span className="text-slate-500">{item.user_name}</span>
                      )}
                    </td>
                    <td className="px-5 py-3.5 font-mono text-xs text-slate-600">
                      {item.failure_code || '—'}
                    </td>
                    <td className="px-5 py-3.5 font-mono text-xs text-slate-600">
                      {item.ip_address || '—'}
                    </td>
                    <td className="px-5 py-3.5 text-xs text-slate-500">
                      {item.occurred_at ? new Date(item.occurred_at).toLocaleString() : '—'}
                    </td>
                  </tr>
                ))}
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
export default AdminLoginHistory;

