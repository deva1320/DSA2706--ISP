import { AlertCircle, CheckCircle2, RefreshCw, X } from 'lucide-react';

export function FeedbackBanner({
  type = 'error',
  message,
  onDismiss,
  onRetry,
  retrying = false,
  retryLabel = 'Retry',
}) {
  if (!message) return null;

  const isSuccess = type === 'success';
  return (
    <div
      role={isSuccess ? 'status' : 'alert'}
      className={`flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-sm ${
        isSuccess
          ? 'border-[#159B72]/30 bg-[#159B72]/10 text-[#117A5A]'
          : 'border-[#DC3545]/30 bg-[#DC3545]/10 text-[#B02A37]'
      }`}
    >
      <div className="flex items-start gap-2.5">
        {isSuccess ? (
          <CheckCircle2 className="w-4 h-4 mt-0.5 shrink-0 text-[#159B72]" />
        ) : (
          <AlertCircle className="w-4 h-4 mt-0.5 shrink-0 text-[#DC3545]" />
        )}
        <span>{message}</span>
      </div>
      <div className="flex items-center gap-2 shrink-0">
        {onRetry && !isSuccess && (
          <button
            type="button"
            disabled={retrying}
            onClick={onRetry}
            className="inline-flex items-center gap-1 rounded-lg border border-[#DC3545]/30 bg-white hover:bg-[#DC3545]/5 px-2.5 py-1 text-xs font-semibold text-[#B02A37] transition-colors disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${retrying ? 'animate-spin' : ''}`} />
            <span>{retrying ? 'Retrying...' : retryLabel}</span>
          </button>
        )}
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            aria-label="Dismiss message"
            className="opacity-70 hover:opacity-100 p-0.5 rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
          >
            <X className="w-4 h-4" />
          </button>
        )}
      </div>
    </div>
  );
}
