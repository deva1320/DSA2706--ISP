import { useEffect, useRef, useState } from 'react';
import { Loader2, Save, Store } from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { updateMerchantProfile } from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';
import { AccountStatusBadge, RoleBadge } from '../../components/ui/StatusBadge';

export function MerchantProfile() {
  const { user, refreshSession } = useAuth();
  const merchant = user?.merchant;

  const [businessName, setBusinessName] = useState(merchant?.merchant_name || '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');
  const savingRef = useRef(false);

  useEffect(() => {
    setBusinessName(merchant?.merchant_name || '');
  }, [merchant?.merchant_name]);

  async function handleSave(event) {
    event.preventDefault();
    if (savingRef.current) return;

    setError('');
    setSuccessMsg('');

    const normalized = businessName.trim().replace(/\s+/g, ' ');
    if (normalized.length < 2 || normalized.length > 150) {
      setError('Business name must be between 2 and 150 characters.');
      return;
    }
    if (normalized.includes('<') || normalized.includes('>')) {
      setError('Business name contains unsupported characters.');
      return;
    }

    savingRef.current = true;
    setSaving(true);
    try {
      const res = await updateMerchantProfile({ merchant_name: normalized });
      setBusinessName(res?.merchant?.merchant_name || normalized);
      await refreshSession();
      setSuccessMsg(
        res?.changed
          ? `Business name updated to "${res?.merchant?.merchant_name || normalized}".`
          : 'Business name is already up to date.'
      );
    } catch (err) {
      setError(err?.message || 'Unable to update merchant business name.');
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Merchant Profile"
        description="Manage your authenticated business display name and inspect cryptographic signing status."
      />

      <div className="max-w-2xl space-y-4">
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
      </div>

      <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 max-w-2xl space-y-6">
        <div className="flex items-center gap-3 pb-5 border-b border-[#E8E8EF]">
          <div className="w-11 h-11 rounded-xl bg-[#F3EAFE] text-[#5F259F] flex items-center justify-center shrink-0">
            <Store className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <h3 className="text-base font-semibold text-[#172033] truncate">
              {merchant?.merchant_name || user?.full_name || 'Merchant Account'}
            </h3>
            <p className="text-xs text-[#697386] truncate">{user?.email}</p>
          </div>
        </div>

        <form onSubmit={handleSave} className="space-y-4 pb-5 border-b border-[#E8E8EF]" noValidate>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label
                htmlFor="merchant-business-name"
                className="block text-xs font-semibold text-[#172033] mb-1.5"
              >
                Business Name (Editable)
              </label>
              <input
                id="merchant-business-name"
                type="text"
                maxLength={150}
                value={businessName}
                onChange={(e) => setBusinessName(e.target.value)}
                disabled={saving}
                placeholder="Enter registered business name"
                className="w-full px-3.5 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F] disabled:opacity-60"
              />
            </div>

            <div>
              <label
                htmlFor="merchant-code-readonly"
                className="block text-xs font-semibold text-[#697386] mb-1.5"
              >
                Merchant Code (Immutable)
              </label>
              <input
                id="merchant-code-readonly"
                type="text"
                readOnly
                value={merchant?.merchant_code || '—'}
                className="w-full px-3.5 py-2 text-sm rounded-lg border border-[#E8E8EF] bg-[#F7F7FA] text-[#172033] font-mono"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-2 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-medium px-4 py-2 shadow-xs transition-colors disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
            >
              {saving ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Save className="w-4 h-4" />
              )}
              <span>{saving ? 'Saving...' : 'Save Business Name'}</span>
            </button>

            {businessName !== (merchant?.merchant_name || '') && !saving && (
              <button
                type="button"
                onClick={() => {
                  setBusinessName(merchant?.merchant_name || '');
                  setError('');
                }}
                className="px-3.5 py-2 rounded-lg border border-[#E8E8EF] bg-white hover:bg-[#F7F7FA] text-xs font-medium text-[#697386]"
              >
                Reset
              </button>
            )}
          </div>
        </form>

        <dl className="space-y-3 text-sm">
          <div className="flex justify-between py-2 border-b border-[#E8E8EF]">
            <dt className="text-[#697386]">Application Role</dt>
            <dd>
              <RoleBadge role={user?.role} />
            </dd>
          </div>
          <div className="flex justify-between py-2 border-b border-[#E8E8EF]">
            <dt className="text-[#697386]">Account Status</dt>
            <dd>
              <AccountStatusBadge isActive={user?.is_active !== false} />
            </dd>
          </div>
          <div className="flex justify-between py-2 border-b border-[#E8E8EF]">
            <dt className="text-[#697386]">Signing Architecture</dt>
            <dd className="text-[#172033] font-medium">
              Platform-Managed ECDSA P-256 (SHA-256)
            </dd>
          </div>
          <div className="flex justify-between py-2">
            <dt className="text-[#697386]">Per-Merchant Override Key</dt>
            <dd className="text-[#697386] text-xs">
              {merchant?.has_merchant_public_key
                ? 'Configured'
                : 'Not required (uses platform registry)'}
            </dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
export default MerchantProfile;
