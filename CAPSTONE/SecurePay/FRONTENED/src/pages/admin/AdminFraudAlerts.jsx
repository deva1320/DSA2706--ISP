import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
import {
  fetchAdminFraudAlerts,
  updateAdminFraudAlert,
} from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { EmptyState } from '../../components/ui/EmptyState';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { TableSkeleton } from '../../components/ui/Skeleton';

const SEVERITY_BADGE = {
  critical: 'bg-rose-100 text-rose-800 border-rose-200',
  high: 'bg-orange-100 text-orange-800 border-orange-200',
  medium: 'bg-amber-100 text-amber-800 border-amber-200',
  low: 'bg-slate-100 text-slate-700 border-slate-200',
};

const STATUS_BADGE = {
  open: 'bg-[#DC3545]/10 text-[#DC3545] border-[#DC3545]/25',
  reviewed: 'bg-[#F3EAFE] text-[#5F259F] border-[#7B3FC6]/30',
  investigating: 'bg-[#D99A23]/12 text-[#9A6B12] border-[#D99A23]/30',
  resolved: 'bg-[#159B72]/10 text-[#159B72] border-[#159B72]/25',
  dismissed: 'bg-[#F7F7FA] text-[#697386] border-[#E8E8EF]',
};

export function AdminFraudAlerts() {
  const [data, setData] = useState({
    items: [],
    total: 0,
    page: 1,
    per_page: 15,
    total_pages: 1,
  });
  const [statusFilter, setStatusFilter] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);

  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  const [pendingAction, setPendingAction] = useState(null);
  const [note, setNote] = useState('');
  const [updating, setUpdating] = useState(false);
  const updatingRef = useRef(false);

  const hasActiveFilters = Boolean(
    statusFilter || severityFilter || typeFilter || dateFrom || dateTo
  );

  const loadAlerts = useCallback(
    async ({ forceRefresh = false, signal } = {}) => {
      setLoading(true);
      setError('');
      try {
        const res = await fetchAdminFraudAlerts({
          status: statusFilter,
          severity: severityFilter,
          alertType: typeFilter,
          dateFrom,
          dateTo,
          page,
          perPage: 15,
          forceRefresh,
          signal,
        });
        setData(res);
        setHasLoaded(true);
      } catch (err) {
        if (err?.code !== 'REQUEST_ABORTED') {
          setError(err?.message || 'Unable to load fraud alerts.');
        }
      } finally {
        setLoading(false);
      }
    },
    [statusFilter, severityFilter, typeFilter, dateFrom, dateTo, page]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadAlerts({ signal: controller.signal });
    return () => controller.abort();
  }, [loadAlerts]);

  async function handleConfirmUpdate() {
    if (!pendingAction || updatingRef.current) return;
    updatingRef.current = true;
    setUpdating(true);
    setError('');
    setSuccessMsg('');
    try {
      await updateAdminFraudAlert(pendingAction.alert.id, {
        status: pendingAction.nextStatus,
        note: note.trim() || undefined,
      });
      setSuccessMsg(
        `Alert #${pendingAction.alert.id} marked as ${pendingAction.nextStatus}.`
      );
      setPendingAction(null);
      setNote('');
      await loadAlerts({ forceRefresh: true });
    } catch (err) {
      setPendingAction(null);
      setError(err?.message || 'Unable to update fraud alert.');
    } finally {
      updatingRef.current = false;
      setUpdating(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Fraud Alerts"
        description="Deterministic detections for invalid signatures, tampering, replay attempts, expired QRs, and verification bursts."
        badge={
          hasActiveFilters
            ? `${data.total} Matching Alert${data.total === 1 ? '' : 's'}`
            : `${data.total} Alert${data.total === 1 ? '' : 's'}`
        }
        action={
          <button
            type="button"
            disabled={loading}
            onClick={() => loadAlerts({ forceRefresh: true })}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 active:scale-[0.99] text-slate-700 text-sm font-medium px-3.5 py-2 transition-all disabled:opacity-60"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            <span>{loading && hasLoaded ? 'Refreshing...' : 'Refresh'}</span>
          </button>
        }
      />

      <FeedbackBanner
        type="success"
        message={successMsg}
        onDismiss={() => setSuccessMsg('')}
      />
      <FeedbackBanner
        type="error"
        message={error}
        onDismiss={() => setError('')}
      />

      {/* Server-side Filter Toolbar */}
      <section className="bg-white border border-slate-200 rounded-2xl shadow-card p-4 sm:p-5">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <select
            aria-label="Filter by alert status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white text-slate-800"
          >
            <option value="">All Statuses</option>
            <option value="open">Open</option>
            <option value="reviewed">Reviewed</option>
            <option value="investigating">Investigating</option>
            <option value="resolved">Resolved</option>
            <option value="dismissed">Dismissed</option>
          </select>

          <select
            aria-label="Filter by severity"
            value={severityFilter}
            onChange={(e) => {
              setSeverityFilter(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white text-slate-800"
          >
            <option value="">All Severities</option>
            <option value="critical">Critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>

          <select
            aria-label="Filter by alert type"
            value={typeFilter}
            onChange={(e) => {
              setTypeFilter(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white text-slate-800"
          >
            <option value="">All Types</option>
            <option value="invalid_signature">Invalid Signature</option>
            <option value="payload_mismatch">Payload Mismatch</option>
            <option value="replay_attack">Replay Attack</option>
            <option value="expired_qr">Expired QR</option>
            <option value="untrusted_merchant">Untrusted Merchant</option>
            <option value="malformed_qr">Malformed QR</option>
            <option value="repeated_failed_verifications">
              Repeated Failed Attempts
            </option>
          </select>

          <input
            type="date"
            aria-label="From date"
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white text-slate-800"
          />

          <input
            type="date"
            aria-label="To date"
            value={dateTo}
            onChange={(e) => {
              setDateTo(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white text-slate-800"
          />
        </div>
        {hasActiveFilters && (
          <div className="mt-3 flex justify-end">
            <button
              type="button"
              onClick={() => {
                setStatusFilter('');
                setSeverityFilter('');
                setTypeFilter('');
                setDateFrom('');
                setDateTo('');
                setPage(1);
              }}
              className="text-xs font-medium text-[#5F259F] hover:underline"
            >
              Clear Filters
            </button>
          </div>
        )}
      </section>

      {loading && !hasLoaded ? (
        <TableSkeleton rows={5} />
      ) : data.items.length === 0 ? (
        <EmptyState
          icon={ShieldAlert}
          title="No matching fraud alerts"
          description="No security alerts match the current filter criteria."
        />
      ) : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl shadow-card overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-5 py-3 font-semibold">Alert</th>
                  <th className="px-5 py-3 font-semibold">Severity</th>
                  <th className="px-5 py-3 font-semibold">Status</th>
                  <th className="px-5 py-3 font-semibold">Description</th>
                  <th className="px-5 py-3 font-semibold text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((alert) => (
                  <tr key={alert.id} className="hover:bg-slate-50/70">
                    <td className="px-5 py-3.5">
                      <span className="font-mono text-xs font-semibold text-slate-900 block">
                        {alert.alert_type}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        Alert #{alert.id}
                        {alert.transaction_id ? ` · Tx #${alert.transaction_id}` : ''}
                      </span>
                    </td>
                    <td className="px-5 py-3.5">
                      <span
                        className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-semibold border capitalize ${
                          SEVERITY_BADGE[alert.severity] || SEVERITY_BADGE.low
                        }`}
                      >
                        {alert.severity}
                      </span>
                    </td>
                    <td className="px-5 py-3.5">
                      <span
                        className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-semibold border capitalize ${
                          STATUS_BADGE[alert.status] || STATUS_BADGE.open
                        }`}
                      >
                        {alert.status}
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-slate-600 max-w-md">
                      {alert.description}
                    </td>
                    <td className="px-5 py-3.5 text-right whitespace-nowrap space-x-2">
                      {alert.status === 'open' && (
                        <button
                          type="button"
                          disabled={updating}
                          onClick={() => {
                            setNote('');
                            setPendingAction({ alert, nextStatus: 'reviewed' });
                          }}
                          className="px-2.5 py-1 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] text-white text-xs font-medium disabled:opacity-50"
                        >
                          Mark Reviewed
                        </button>
                      )}
                      {alert.status !== 'resolved' && alert.status !== 'dismissed' && (
                        <>
                          <button
                            type="button"
                            disabled={updating}
                            onClick={() => {
                              setNote('');
                              setPendingAction({ alert, nextStatus: 'resolved' });
                            }}
                            className="px-2.5 py-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium disabled:opacity-50"
                          >
                            Resolve
                          </button>
                          <button
                            type="button"
                            disabled={updating}
                            onClick={() => {
                              setNote('');
                              setPendingAction({ alert, nextStatus: 'dismissed' });
                            }}
                            className="px-2.5 py-1 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 text-slate-600 text-xs font-medium disabled:opacity-50"
                          >
                            Dismiss
                          </button>
                        </>
                      )}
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

      <ConfirmDialog
        open={Boolean(pendingAction)}
        title="Update Fraud Alert Status"
        description="This action records your administrative review decision in PostgreSQL audit logs."
        confirmLabel="Confirm Status Update"
        loading={updating}
        onConfirm={handleConfirmUpdate}
        onCancel={() => {
          if (!updating) setPendingAction(null);
        }}
      >
        {pendingAction && (
          <div className="space-y-3 text-sm">
            <div className="rounded-xl bg-[#F7F7FA] border border-[#E8E8EF] p-3.5">
              <p className="font-mono text-xs font-semibold text-[#172033]">
                Alert #{pendingAction.alert.id} — {pendingAction.alert.alert_type}
              </p>
              <p className="text-xs text-[#697386] mt-1">
                Transition: <strong className="capitalize">{pendingAction.alert.status}</strong> →{' '}
                <strong className="capitalize text-[#5F259F]">
                  {pendingAction.nextStatus}
                </strong>
              </p>
            </div>
            <div>
              <label
                htmlFor="alert-review-note"
                className="block text-xs font-medium text-slate-700 mb-1"
              >
                Review Note (optional)
              </label>
              <input
                id="alert-review-note"
                type="text"
                maxLength={200}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="e.g., Confirmed test replay attempt"
                className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300"
              />
            </div>
          </div>
        )}
      </ConfirmDialog>
    </div>
  );
}
export default AdminFraudAlerts;
