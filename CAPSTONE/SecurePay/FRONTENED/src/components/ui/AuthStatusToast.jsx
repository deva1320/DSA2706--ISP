import { CheckCircle2, Loader2 } from 'lucide-react';

export function AuthStatusToast({ status = 'idle' }) {
  if (status !== 'redirecting' && status !== 'authenticated') {
    return null;
  }

  const isAuthenticated = status === 'authenticated';

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="auth-status-indicator"
      className="pointer-events-none fixed top-4 right-4 z-50 inline-flex items-center gap-2 rounded-xl border border-[#159B72]/30 bg-[#ECFDF5] px-3.5 py-2 text-xs sm:text-sm font-medium text-[#117A5A] shadow-sm transition-all duration-200"
    >
      {isAuthenticated ? (
        <CheckCircle2
          className="w-4 h-4 text-[#159B72] shrink-0"
          aria-hidden="true"
          data-testid="auth-status-checkmark"
        />
      ) : (
        <Loader2
          className="w-4 h-4 text-[#159B72] animate-spin shrink-0"
          aria-hidden="true"
          data-testid="auth-status-spinner"
        />
      )}
      <span>Redirecting to SecurePay</span>
    </div>
  );
}
