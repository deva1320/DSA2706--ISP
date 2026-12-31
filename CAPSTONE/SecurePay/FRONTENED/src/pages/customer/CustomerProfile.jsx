import { UserCircle2 } from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { PageHeader } from '../../components/ui/PageHeader';
import { AccountStatusBadge, RoleBadge } from '../../components/ui/StatusBadge';

export function CustomerProfile() {
  const { user } = useAuth();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Profile"
        description="Your Google-verified SecurePay identity and session metadata."
      />

      <section className="bg-white border border-slate-200 rounded-2xl shadow-card p-6 max-w-2xl">
        <div className="flex items-center gap-4 pb-6 border-b border-slate-100">
          {user?.profile_picture ? (
            <img
              src={user.profile_picture}
              alt={user.full_name || 'Profile'}
              referrerPolicy="no-referrer"
              className="w-14 h-14 rounded-full object-cover border border-slate-200"
            />
          ) : (
            <div className="w-14 h-14 rounded-full bg-[#5F259F] text-white flex items-center justify-center">
              <UserCircle2 className="w-7 h-7" />
            </div>
          )}
          <div>
            <h3 className="text-lg font-semibold text-slate-900">
              {user?.full_name || 'SecurePay Customer'}
            </h3>
            <p className="text-sm text-slate-500">{user?.email}</p>
          </div>
        </div>

        <dl className="mt-5 space-y-3 text-sm">
          <div className="flex justify-between py-2 border-b border-slate-100">
            <dt className="text-slate-500">Application Role</dt>
            <dd>
              <RoleBadge role={user?.role} />
            </dd>
          </div>
          <div className="flex justify-between py-2 border-b border-slate-100">
            <dt className="text-slate-500">Account Status</dt>
            <dd>
              <AccountStatusBadge isActive={user?.is_active !== false} />
            </dd>
          </div>
          <div className="flex justify-between py-2 border-b border-slate-100">
            <dt className="text-slate-500">Username</dt>
            <dd className="font-mono text-xs bg-slate-100 px-2 py-1 rounded text-slate-800">
              {user?.username || '—'}
            </dd>
          </div>
          <div className="flex justify-between py-2 border-b border-slate-100">
            <dt className="text-slate-500">Identity Provider</dt>
            <dd className="font-medium text-slate-900">Google OpenID Connect</dd>
          </div>
          <div className="flex justify-between py-2">
            <dt className="text-slate-500">Last Sign-In</dt>
            <dd className="text-slate-700">
              {user?.last_login_at ? new Date(user.last_login_at).toLocaleString() : '—'}
            </dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
export default CustomerProfile;

