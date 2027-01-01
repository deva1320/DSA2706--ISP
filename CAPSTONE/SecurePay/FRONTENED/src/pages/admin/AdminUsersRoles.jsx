import { useCallback, useEffect, useState } from 'react';
import {
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Search,
  Shield,
  Users,
} from 'lucide-react';
import {
  fetchAdminUsers,
  updateAdminUserRole,
} from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { EmptyState } from '../../components/ui/EmptyState';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import {
  AccountStatusBadge,
  RoleBadge,
  formatRoleLabel,
} from '../../components/ui/StatusBadge';
import { TableSkeleton } from '../../components/ui/Skeleton';

export function AdminUsersRoles() {
  const [usersData, setUsersData] = useState({
    items: [],
    total: 0,
    page: 1,
    per_page: 10,
    total_pages: 1,
  });
  const [searchInput, setSearchInput] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [roleFilter, setRoleFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [page, setPage] = useState(1);

  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  const [pendingChange, setPendingChange] = useState(null);
  const [selectedUser, setSelectedUser] = useState(null);
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const loadUsers = useCallback(
    async ({ forceRefresh = false, signal } = {}) => {
      setLoading(true);
      setError('');
      try {
        const data = await fetchAdminUsers({
          q: appliedSearch,
          role: roleFilter,
          status: statusFilter,
          page,
          perPage: 10,
          forceRefresh,
          signal,
        });
        setUsersData(data);
        setHasLoaded(true);
      } catch (err) {
        if (err?.code !== 'REQUEST_ABORTED') {
          setError(err?.message || 'Unable to load users.');
        }
      } finally {
        setLoading(false);
      }
    },
    [appliedSearch, roleFilter, statusFilter, page]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadUsers({ signal: controller.signal });
    return () => controller.abort();
  }, [loadUsers]);

  function handleSearchSubmit(event) {
    event.preventDefault();
    setPage(1);
    setAppliedSearch(searchInput.trim());
  }

  function openRoleDialog(targetUser, targetRole) {
    setError('');
    setSuccessMsg('');
    setReason('');
    setPendingChange({ user: targetUser, targetRole });
  }

  async function handleConfirmRoleChange() {
    if (!pendingChange) return;
    setSubmitting(true);
    setError('');
    setSuccessMsg('');
    try {
      const res = await updateAdminUserRole(pendingChange.user.id, {
        role: pendingChange.targetRole,
        reason: reason.trim() || undefined,
      });
      setPendingChange(null);
      setReason('');
      setSuccessMsg(
        `Updated ${res.user.email} from ${formatRoleLabel(res.previous_role)} to ${formatRoleLabel(res.new_role)}.`
      );
      await loadUsers({ forceRefresh: true });
    } catch (err) {
      setPendingChange(null);
      setError(err?.message || 'Failed to update user role.');
    } finally {
      setSubmitting(false);
    }
  }

  function renderRoleAction(item) {
    if (item.role === 'admin') {
      return (
        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#697386]">
          <Shield className="w-3.5 h-3.5 text-[#111827]" />
          <span>Protected Admin</span>
        </span>
      );
    }
    if (!item.is_active) {
      return (
        <span className="text-xs text-slate-400">Inactive account</span>
      );
    }

    if (item.role === 'customer') {
      return (
        <button
          type="button"
          onClick={() => openRoleDialog(item, 'merchant')}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-xs font-medium shadow-xs transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
        >
          <span>Promote to Merchant</span>
        </button>
      );
    }

    if (item.role === 'merchant') {
      return (
        <button
          type="button"
          onClick={() => openRoleDialog(item, 'customer')}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[#E8E8EF] bg-white hover:bg-[#F3EAFE]/60 text-[#172033] text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
        >
          <span>Convert to Customer</span>
        </button>
      );
    }

    return null;
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Users & Roles"
        description="Search accounts and convert users between Customer (User) and Merchant roles."
        badge={`${usersData.total} Total`}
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

      {/* Search & Filter Toolbar */}
      <section className="bg-white border border-slate-200 rounded-2xl shadow-card p-4 sm:p-5">
        <form
          onSubmit={handleSearchSubmit}
          className="flex flex-col md:flex-row gap-3 items-stretch md:items-center"
        >
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="search"
              aria-label="Search users"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search by name or Google email..."
              className="w-full pl-10 pr-3.5 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] placeholder:text-[#697386] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            />
          </div>

          <div className="flex flex-wrap sm:flex-nowrap gap-3">
            <select
              aria-label="Filter by role"
              value={roleFilter}
              onChange={(e) => {
                setRoleFilter(e.target.value);
                setPage(1);
              }}
              className="px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            >
              <option value="">All Roles</option>
              <option value="customer">Customer (User)</option>
              <option value="merchant">Merchant</option>
              <option value="admin">Admin</option>
            </select>

            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              className="px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            >
              <option value="">All Statuses</option>
              <option value="active">Active</option>
              <option value="inactive">Inactive</option>
            </select>

            <button
              type="submit"
              disabled={loading}
              className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:scale-[0.99] text-white text-sm font-medium transition-all disabled:opacity-70 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
            >
              {loading && hasLoaded && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>Search</span>
            </button>
          </div>
        </form>
      </section>

      {/* Results */}
      {loading && !hasLoaded ? (
        <TableSkeleton rows={5} />
      ) : usersData.items.length === 0 ? (
        <EmptyState
          icon={Users}
          title="No matching user accounts"
          description="Try clearing your search or role filter to view provisioned and onboarded Google accounts."
        />
      ) : (
        <>
          {/* Desktop table */}
          <div className="hidden md:block bg-white border border-slate-200 rounded-2xl shadow-card overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-[#F7F7FA] text-[#697386] border-b border-[#E8E8EF]">
                <tr>
                  <th className="px-5 py-3.5 font-semibold">User</th>
                  <th className="px-5 py-3.5 font-semibold">Role</th>
                  <th className="px-5 py-3.5 font-semibold">Status</th>
                  <th className="px-5 py-3.5 font-semibold">Activity</th>
                  <th className="px-5 py-3.5 font-semibold text-right">Role Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {usersData.items.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-50/70">
                    <td className="px-5 py-4">
                      <p className="font-semibold text-slate-900">
                        {item.full_name || 'Google User'}
                      </p>
                      <p className="text-xs text-slate-500">{item.email}</p>
                      {item.merchant?.merchant_code && (
                        <span className="inline-block mt-1 font-mono text-[11px] bg-slate-100 text-slate-700 px-1.5 py-0.5 rounded">
                          {item.merchant.merchant_code}
                        </span>
                      )}
                    </td>
                    <td className="px-5 py-4">
                      <RoleBadge role={item.role} />
                    </td>
                    <td className="px-5 py-4">
                      <AccountStatusBadge isActive={item.is_active} />
                    </td>
                    <td className="px-5 py-4 text-xs text-slate-500">
                      <span className="block text-slate-700 font-medium">
                        {item.login_count ?? 0} sign-in(s)
                      </span>
                      <span>
                        {item.last_login_at
                          ? new Date(item.last_login_at).toLocaleDateString()
                          : 'Never signed in'}
                      </span>
                    </td>
                    <td className="px-5 py-4 text-right">
                      <div className="inline-flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() =>
                            setSelectedUser(selectedUser?.id === item.id ? null : item)
                          }
                          className="inline-flex items-center px-2.5 py-1.5 rounded-lg border border-[#E8E8EF] bg-white hover:bg-[#F7F7FA] text-xs font-medium text-[#172033]"
                        >
                          {selectedUser?.id === item.id ? 'Hide' : 'Details'}
                        </button>
                        {renderRoleAction(item)}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Mobile responsive card list */}
          <div className="md:hidden space-y-3">
            {usersData.items.map((item) => (
              <article
                key={item.id}
                className="bg-white border border-slate-200 rounded-2xl shadow-card p-4 space-y-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="font-semibold text-slate-900 truncate">
                      {item.full_name || 'Google User'}
                    </p>
                    <p className="text-xs text-slate-500 truncate">{item.email}</p>
                  </div>
                  <AccountStatusBadge isActive={item.is_active} />
                </div>
                <div className="flex items-center justify-between gap-2 pt-2 border-t border-slate-100">
                  <RoleBadge role={item.role} />
                  <div className="inline-flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() =>
                        setSelectedUser(selectedUser?.id === item.id ? null : item)
                      }
                      className="inline-flex items-center px-2.5 py-1.5 rounded-lg border border-[#E8E8EF] bg-white hover:bg-[#F7F7FA] text-xs font-medium text-[#172033]"
                    >
                      {selectedUser?.id === item.id ? 'Hide' : 'Details'}
                    </button>
                    {renderRoleAction(item)}
                  </div>
                </div>
              </article>
            ))}
          </div>

          {selectedUser && (
            <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-5 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-[#172033]">
                  Account Details — {selectedUser.full_name || selectedUser.email}
                </h3>
                <button
                  type="button"
                  onClick={() => setSelectedUser(null)}
                  className="text-xs font-medium text-[#5F259F] hover:underline"
                >
                  Close
                </button>
              </div>
              <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
                <div>
                  <dt className="text-[#697386]">User ID / Username</dt>
                  <dd className="font-mono font-medium text-[#172033]">
                    #{selectedUser.id} · {selectedUser.username || '—'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[#697386]">Verified Google Email</dt>
                  <dd className="font-medium text-[#172033] truncate">
                    {selectedUser.email}
                  </dd>
                </div>
                <div>
                  <dt className="text-[#697386]">Sign-In Activity</dt>
                  <dd className="text-[#172033]">
                    {selectedUser.login_count ?? 0} total ·{' '}
                    {selectedUser.last_login_at
                      ? new Date(selectedUser.last_login_at).toLocaleString()
                      : 'Never signed in'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[#697386]">Merchant Profile</dt>
                  <dd className="text-[#172033]">
                    {selectedUser.merchant
                      ? `${selectedUser.merchant.merchant_name} (${selectedUser.merchant.merchant_code})`
                      : 'Not a merchant'}
                  </dd>
                </div>
              </dl>
            </section>
          )}

          {/* Pagination */}
          {usersData.total_pages > 1 && (
            <div className="flex items-center justify-between bg-white border border-slate-200 rounded-xl px-4 py-3 text-sm">
              <span className="text-slate-600">
                Page {usersData.page} of {usersData.total_pages}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={usersData.page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-slate-700 disabled:opacity-40"
                >
                  <ChevronLeft className="w-4 h-4" />
                  <span>Previous</span>
                </button>
                <button
                  type="button"
                  disabled={usersData.page >= usersData.total_pages}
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

      {/* Confirmation Dialog */}
      <ConfirmDialog
        open={Boolean(pendingChange)}
        title="Confirm Role Change"
        description="This action updates backend authorization in Neon PostgreSQL, records an audit log entry, and revokes active sessions for this user."
        confirmLabel="Confirm Role Change"
        loading={submitting}
        onConfirm={handleConfirmRoleChange}
        onCancel={() => {
          if (!submitting) setPendingChange(null);
        }}
      >
        {pendingChange && (
          <div className="space-y-4">
            <div className="rounded-xl bg-[#F7F7FA] border border-[#E8E8EF] p-4 space-y-2.5 text-sm">
              <div>
                <span className="text-xs text-slate-500 block">Target Account</span>
                <span className="font-semibold text-slate-900">
                  {pendingChange.user.full_name || pendingChange.user.email}
                </span>
                <span className="block text-xs text-slate-500">
                  {pendingChange.user.email}
                </span>
              </div>
              <div className="flex items-center gap-2 pt-1">
                <RoleBadge role={pendingChange.user.role} />
                <ArrowRight className="w-4 h-4 text-slate-400" />
                <RoleBadge role={pendingChange.targetRole} />
              </div>
            </div>

            <div>
              <label
                htmlFor="role-change-reason"
                className="block text-xs font-medium text-slate-700 mb-1"
              >
                Audit Reason (optional)
              </label>
              <input
                id="role-change-reason"
                type="text"
                maxLength={200}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="e.g., Approved merchant onboarding request"
                className="w-full px-3 py-2 text-sm rounded-lg border border-[#E8E8EF] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
              />
            </div>
          </div>
        )}
      </ConfirmDialog>
    </div>
  );
}
export default AdminUsersRoles;

