import { useEffect, useRef, useState } from 'react';
import QRCode from 'qrcode';
import {
  Check,
  CheckCircle2,
  Copy,
  Download,
  Info,
  Link2,
  Loader2,
  QrCode,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import {
  createMerchantQrRequest,
  fetchMerchantDashboard,
} from '../../services/dashboardService';
import {
  buildSecurePayDeepLink,
  getConfiguredPublicAppOrigin,
  isLocalhostOrigin,
} from '../../utils/qrParser';
import { PageHeader } from '../../components/ui/PageHeader';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';

export function MerchantGenerateQR() {
  const { user } = useAuth();
  const [merchant, setMerchant] = useState(user?.merchant || null);
  const [supportedCurrencies, setSupportedCurrencies] = useState(['INR']);
  const [qrEnabled, setQrEnabled] = useState(true);
  const [qrReason, setQrReason] = useState('');

  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState('INR');
  const [expiryMinutes, setExpiryMinutes] = useState('5');
  const [description, setDescription] = useState('');

  const [validationError, setValidationError] = useState('');
  const [apiError, setApiError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);

  const [generated, setGenerated] = useState(null);
  const [qrDataUrl, setQrDataUrl] = useState('');
  const [qrFormat, setQrFormat] = useState('deep_link');
  const [deepLinkUrl, setDeepLinkUrl] = useState('');
  const [copiedLink, setCopiedLink] = useState(false);

  const configuredOrigin = getConfiguredPublicAppOrigin();
  const isLocalOrigin = isLocalhostOrigin(configuredOrigin);

  useEffect(() => {
    if (user?.merchant) {
      setMerchant(user.merchant);
    }
  }, [user?.merchant]);

  useEffect(() => {
    const controller = new AbortController();
    fetchMerchantDashboard({ signal: controller.signal })
      .then((data) => {
        if (data?.merchant) setMerchant(data.merchant);
        if (Array.isArray(data?.supported_currencies) && data.supported_currencies.length > 0) {
          setSupportedCurrencies(data.supported_currencies);
          setCurrency(data.supported_currencies[0]);
        }
        if (data?.qr_readiness) {
          setQrEnabled(Boolean(data.qr_readiness.signing_available));
          setQrReason(data.qr_readiness.reason || '');
        } else if (typeof data?.qr_generation_enabled === 'boolean') {
          setQrEnabled(data.qr_generation_enabled);
        }
      })
      .catch((err) => {
        if (err?.code !== 'REQUEST_ABORTED') {
          setApiError(err?.message || 'Unable to load merchant profile.');
        }
      });
    return () => controller.abort();
  }, []);

  async function handleSubmit(event) {
    event.preventDefault();
    if (submittingRef.current) return;

    setValidationError('');
    setApiError('');

    const trimmedAmount = amount.trim();
    const numeric = Number(trimmedAmount);
    if (!trimmedAmount || !Number.isFinite(numeric) || numeric <= 0) {
      setValidationError('Enter a valid positive payment amount greater than zero.');
      return;
    }
    if (!/^\d+(\.\d{1,2})?$/.test(trimmedAmount)) {
      setValidationError('Amount may contain at most 2 decimal places.');
      return;
    }
    if (numeric > 100000) {
      setValidationError('Simulated payment amount cannot exceed 100,000.00.');
      return;
    }
    if (description.trim().length > 140) {
      setValidationError('Description cannot exceed 140 characters.');
      return;
    }

    submittingRef.current = true;
    setSubmitting(true);

    try {
      const data = await createMerchantQrRequest({
        amount: trimmedAmount,
        currency,
        expiry_minutes: Number(expiryMinutes),
        description: description.trim() || undefined,
      });

      const generatedDeepLink = buildSecurePayDeepLink(data.qr_token);
      const qrContent = qrFormat === 'raw_json' ? data.qr_token : generatedDeepLink;
      const imageUrl = await QRCode.toDataURL(qrContent, {
        width: 240,
        margin: 2,
        errorCorrectionLevel: 'M',
      });
      setGenerated(data);
      setDeepLinkUrl(generatedDeepLink);
      setCopiedLink(false);
      setQrDataUrl(imageUrl);
    } catch (err) {
      setApiError(err?.message || 'Unable to generate signed QR request.');
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  async function handleFormatChange(nextFormat) {
    setQrFormat(nextFormat);
    setCopiedLink(false);
    if (!generated?.qr_token) return;
    try {
      const nextContent =
        nextFormat === 'raw_json'
          ? generated.qr_token
          : deepLinkUrl || buildSecurePayDeepLink(generated.qr_token);
      const imageUrl = await QRCode.toDataURL(nextContent, {
        width: 240,
        margin: 2,
        errorCorrectionLevel: 'M',
      });
      setQrDataUrl(imageUrl);
    } catch {
      setApiError('Unable to re-render QR image for the selected format.');
    }
  }

  async function handleCopyDeepLink() {
    if (!deepLinkUrl || typeof navigator === 'undefined' || !navigator.clipboard) {
      return;
    }
    try {
      await navigator.clipboard.writeText(deepLinkUrl);
      setCopiedLink(true);
    } catch {
      setCopiedLink(false);
    }
  }

  function handleReset() {
    setGenerated(null);
    setQrDataUrl('');
    setDeepLinkUrl('');
    setCopiedLink(false);
    setAmount('');
    setDescription('');
    setValidationError('');
    setApiError('');
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Generate Payment QR"
        description="Create an ECDSA P-256 signed, time-limited payment QR request for your merchant store."
        badge="M1 ECDSA Signed"
      />

      {!qrEnabled && (
        <FeedbackBanner
          type="error"
          message={
            qrReason ||
            'QR signing is currently unavailable on the server. Please contact an administrator.'
          }
        />
      )}

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
        <section className="bg-white border border-slate-200 rounded-2xl shadow-card p-6 lg:col-span-3">
          <h3 className="text-base font-semibold text-slate-900 mb-4">
            Signed QR Request Details
          </h3>

          <div className="space-y-3 mb-3">
            <FeedbackBanner
              type="error"
              message={validationError || apiError}
              onDismiss={() => {
                setValidationError('');
                setApiError('');
              }}
            />
          </div>

          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-500 mb-1.5">
                  Merchant Code (Authenticated)
                </label>
                <input
                  type="text"
                  readOnly
                  value={merchant?.merchant_code || 'Assigned on server'}
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg border border-slate-200 bg-slate-50 text-slate-700 font-mono"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-500 mb-1.5">
                  Business Name (Authenticated)
                </label>
                <input
                  type="text"
                  readOnly
                  value={merchant?.merchant_name || user?.full_name || '—'}
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg border border-slate-200 bg-slate-50 text-slate-700"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <div>
                <label
                  htmlFor="qr-currency"
                  className="block text-sm font-medium text-slate-700 mb-1.5"
                >
                  Currency
                </label>
                <select
                  id="qr-currency"
                  value={currency}
                  onChange={(e) => setCurrency(e.target.value)}
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
                >
                  {supportedCurrencies.map((cur) => (
                    <option key={cur} value={cur}>
                      {cur}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label
                  htmlFor="qr-amount"
                  className="block text-sm font-medium text-slate-700 mb-1.5"
                >
                  Amount
                </label>
                <input
                  id="qr-amount"
                  type="text"
                  inputMode="decimal"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  placeholder="250.00"
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
                />
              </div>
              <div>
                <label
                  htmlFor="qr-expiry"
                  className="block text-sm font-medium text-slate-700 mb-1.5"
                >
                  Expiry Window
                </label>
                <select
                  id="qr-expiry"
                  value={expiryMinutes}
                  onChange={(e) => setExpiryMinutes(e.target.value)}
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
                >
                  <option value="1">1 minute</option>
                  <option value="3">3 minutes</option>
                  <option value="5">5 minutes</option>
                  <option value="10">10 minutes</option>
                  <option value="15">15 minutes</option>
                  <option value="30">30 minutes</option>
                </select>
              </div>
            </div>

            <div>
              <label
                htmlFor="qr-description"
                className="block text-sm font-medium text-slate-700 mb-1.5"
              >
                Description / Reference (optional)
              </label>
              <input
                id="qr-description"
                type="text"
                maxLength={140}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="e.g., Lab Print Receipt #42"
                className="w-full px-3.5 py-2.5 text-sm rounded-lg border border-[#E8E8EF] bg-white text-[#172033] focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
              />
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <button
                type="submit"
                disabled={submitting || !qrEnabled}
                className="inline-flex items-center gap-2 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white font-medium text-sm px-5 py-2.5 shadow-sm transition-colors disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F] focus-visible:ring-offset-2"
              >
                {submitting ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <QrCode className="w-4 h-4" />
                )}
                <span>
                  {submitting ? 'Generating signed QR...' : 'Generate Signed QR'}
                </span>
              </button>

              {generated && (
                <button
                  type="button"
                  onClick={handleReset}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-sm font-medium px-4 py-2.5 transition-colors"
                >
                  <RefreshCw className="w-4 h-4" />
                  <span>New Request</span>
                </button>
              )}
            </div>
          </form>
        </section>

        <section className="bg-white border border-slate-200 rounded-2xl shadow-card p-6 lg:col-span-2 flex flex-col justify-center">
          {generated && qrDataUrl ? (
            <div className="space-y-4">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2.5 py-1 rounded-full">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  ECDSA Signed
                </span>
                <span className="font-mono text-[11px] text-slate-500">
                  {generated.key_id}
                </span>
              </div>

              <div className="flex items-center gap-1.5 p-1 rounded-xl bg-[#F7F7FA] border border-[#E8E8EF]">
                <button
                  type="button"
                  onClick={() => handleFormatChange('deep_link')}
                  className={`flex-1 py-1.5 px-2.5 rounded-lg text-xs font-medium transition-colors ${
                    qrFormat === 'deep_link'
                      ? 'bg-[#5F259F] text-white shadow-2xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  SecurePay Deep Link
                </button>
                <button
                  type="button"
                  onClick={() => handleFormatChange('raw_json')}
                  className={`flex-1 py-1.5 px-2.5 rounded-lg text-xs font-medium transition-colors ${
                    qrFormat === 'raw_json'
                      ? 'bg-[#5F259F] text-white shadow-2xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Raw JSON Format
                </button>
              </div>

              <div className="flex justify-center p-4 bg-[#F7F7FA] rounded-xl border border-[#E8E8EF]">
                <img
                  src={qrDataUrl}
                  alt={`Signed QR for ${generated.currency} ${generated.amount}`}
                  className="w-52 h-52 rounded-lg bg-white p-2 shadow-xs"
                />
              </div>

              {qrFormat === 'deep_link' && deepLinkUrl && (
                <div className="space-y-2 rounded-xl border border-[#E8E8EF] bg-[#F7F7FA] p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-[#5F259F]">
                      <Link2 className="w-3.5 h-3.5" />
                      Deep-Link Transport URL
                    </span>
                    <button
                      type="button"
                      onClick={handleCopyDeepLink}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-[#5F259F] hover:text-[#4B168C]"
                    >
                      {copiedLink ? (
                        <>
                          <Check className="w-3 h-3" />
                          <span>Copied</span>
                        </>
                      ) : (
                        <>
                          <Copy className="w-3 h-3" />
                          <span>Copy Link</span>
                        </>
                      )}
                    </button>
                  </div>
                  {isLocalOrigin && (
                    <p className="flex items-start gap-1.5 text-[11px] text-slate-600 leading-relaxed">
                      <Info className="w-3.5 h-3.5 text-slate-500 shrink-0 mt-0.5" />
                      <span>
                        Deep links targeting localhost open cleanly in browsers on this machine; scanning from an external phone requires configuring a reachable HTTPS/LAN dev origin and matching backend CORS/OAuth settings.
                      </span>
                    </p>
                  )}
                </div>
              )}

              <dl className="space-y-2 text-xs">
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Amount</dt>
                  <dd className="font-bold text-slate-900 text-sm">
                    {generated.currency} {generated.amount}
                  </dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Merchant</dt>
                  <dd className="font-medium text-slate-800">
                    {generated.merchant_name} ({generated.merchant_code})
                  </dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Request ID</dt>
                  <dd className="font-mono text-slate-700 truncate max-w-[170px]">
                    {generated.request_id}
                  </dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Issued</dt>
                  <dd className="text-slate-700">
                    {new Date(generated.issued_at).toLocaleTimeString()}
                  </dd>
                </div>
                <div className="flex justify-between py-1">
                  <dt className="text-slate-500">Expires</dt>
                  <dd className="text-slate-700 font-medium">
                    {new Date(generated.expires_at).toLocaleTimeString()}
                  </dd>
                </div>
              </dl>

              <a
                href={qrDataUrl}
                download={`securepay-qr-${generated.request_id.slice(0, 8)}.png`}
                className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-[#111827] hover:bg-[#1F2937] text-white text-sm font-medium px-4 py-2.5 transition-colors"
              >
                <Download className="w-4 h-4" />
                <span>Download QR Image (PNG)</span>
              </a>
            </div>
          ) : (
            <div className="text-center flex flex-col items-center py-6">
              <div className="w-24 h-24 rounded-2xl bg-[#F3EAFE] border border-dashed border-[#7B3FC6]/35 flex items-center justify-center mb-4">
                <ShieldCheck className="w-10 h-10 text-[#5F259F]" />
              </div>
              <h3 className="text-sm font-semibold text-slate-900">
                Ready to Sign Payment Request
              </h3>
              <p className="text-xs text-slate-500 mt-1.5 max-w-xs">
                Enter an amount and expiry window to generate a tamper-evident ECDSA P-256 QR code with a single-use cryptographic nonce.
              </p>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
export default MerchantGenerateQR;
