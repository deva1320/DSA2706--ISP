import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  Lock,
  QrCode,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { fetchHealth, getGoogleLoginUrl } from '../services/authService';
import {
  markLoginPageRendered,
  startLoginPerfTrace,
} from '../utils/loginPerf';
import { savePendingReturnPath } from '../utils/returnPath';

const CALLBACK_ERROR_MESSAGES = {
  account_not_provisioned:
    'Your Google account has not yet been approved for SecurePay access. Please contact an administrator to provision your role.',
  account_inactive:
    'Your account is currently inactive. Please contact a SecurePay administrator.',
  email_not_verified:
    'A verified Google email address is required to access SecurePay.',
  account_conflict:
    'Unable to sign in due to an account identity conflict. Please contact an administrator.',
  invalid_oauth_state:
    'Your sign-in verification expired or was invalid. Please try again.',
  google_auth_cancelled:
    'Google Sign-In was cancelled before completion.',
  google_verification_failed:
    'Google identity verification failed. Please try again.',
  database_unavailable:
    'Unable to reach the authentication database. Check internet or DNS connectivity and try again.',
  session_creation_failed:
    'Your session could not be established after Google Sign-In. Please try again.',
  network_timeout:
    'Authentication timed out while verifying your session. Please check your connection and try again.',
  google_auth_failed:
    'Unable to complete Google Sign-In. Please try again.',
};

function GoogleMark() {
  return (
    <span className="w-6 h-6 rounded-full bg-white flex items-center justify-center shrink-0 shadow-2xs">
      <svg className="w-4 h-4" viewBox="0 0 24 24" aria-hidden="true">
        <path
          fill="#4285F4"
          d="M23.49 12.27c0-.79-.07-1.54-.2-2.27H12v4.51h6.47a5.54 5.54 0 0 1-2.4 3.63v3.01h3.88c2.27-2.09 3.54-5.17 3.54-8.88z"
        />
        <path
          fill="#34A853"
          d="M12 24c3.24 0 5.95-1.07 7.93-2.91l-3.88-3.01c-1.07.72-2.45 1.15-4.05 1.15-3.12 0-5.76-2.11-6.7-4.95H1.29v3.1A12 12 0 0 0 12 24z"
        />
        <path
          fill="#FBBC05"
          d="M5.3 14.28A7.2 7.2 0 0 1 4.93 12c0-.79.14-1.56.37-2.28v-3.1H1.29A12 12 0 0 0 0 12c0 1.94.46 3.77 1.29 5.38l4.01-3.1z"
        />
        <path
          fill="#EA4335"
          d="M12 4.77c1.76 0 3.34.61 4.58 1.8l3.44-3.44C17.95 1.19 15.24 0 12 0A12 12 0 0 0 1.29 6.62l4.01 3.1C6.24 6.88 8.88 4.77 12 4.77z"
        />
      </svg>
    </span>
  );
}

export function Login({ onRedirect }) {
  const {
    slowWakeNotice,
    error: authError,
    connectionIssue,
    refreshSession,
    clearError,
    startRedirectIndicator,
    resetRedirectIndicator,
  } = useAuth();
  const [searchParams] = useSearchParams();
  const location = useLocation();
  const [redirecting, setRedirecting] = useState(false);
  const [checkingHealth, setCheckingHealth] = useState(false);
  const [healthFeedback, setHealthFeedback] = useState(null);
  const isRedirectingRef = useRef(false);

  const errorCode = searchParams.get('error');
  const queryErrorMessage = errorCode
    ? CALLBACK_ERROR_MESSAGES[errorCode] || CALLBACK_ERROR_MESSAGES.google_auth_failed
    : '';
  const displayError = queryErrorMessage || authError;
  const showConnectionCheck =
    errorCode === 'database_unavailable' ||
    errorCode === 'network_timeout' ||
    Boolean(connectionIssue);

  useEffect(() => {
    markLoginPageRendered();
    isRedirectingRef.current = false;
    setRedirecting(false);
    resetRedirectIndicator?.();

    const handlePageShow = () => {
      isRedirectingRef.current = false;
      setRedirecting(false);
      resetRedirectIndicator?.();
    };
    window.addEventListener('pageshow', handlePageShow);
    return () => window.removeEventListener('pageshow', handlePageShow);
  }, [errorCode, resetRedirectIndicator]);

  function handleGoogleSignIn() {
    if (isRedirectingRef.current) {
      return;
    }
    isRedirectingRef.current = true;
    clearError();
    setHealthFeedback(null);
    setRedirecting(true);
    startRedirectIndicator?.();
    if (location.state?.from) {
      savePendingReturnPath(location.state.from);
    }
    const cid = startLoginPerfTrace();
    if (typeof onRedirect === 'function') {
      onRedirect(getGoogleLoginUrl());
    } else {
      window.location.assign(getGoogleLoginUrl(cid));
    }
  }

  async function handleCheckDatabaseConnection() {
    if (checkingHealth) return;
    setCheckingHealth(true);
    setHealthFeedback(null);
    try {
      const health = await fetchHealth();
      if (health?.database === 'connected') {
        clearError();
        setHealthFeedback({
          type: 'success',
          message: 'Database connection restored. You can sign in with Google now.',
        });
        await refreshSession();
      } else {
        setHealthFeedback({
          type: 'error',
          message: 'Database connection is still unavailable. Please try again shortly.',
        });
      }
    } catch (err) {
      setHealthFeedback({
        type: 'error',
        message:
          err?.details?.diagnostic_message ||
          err?.message ||
          'Database is currently unreachable from the server.',
      });
    } finally {
      setCheckingHealth(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#F7F7FA] flex flex-col justify-center items-center px-4 py-12">
      <div className="w-full max-w-[420px]">
        {/* Brand header */}
        <div className="flex flex-col items-center text-center mb-8">
          <Link
            to="/"
            className="w-12 h-12 rounded-2xl bg-[#5F259F] flex items-center justify-center shadow-card mb-3.5 hover:bg-[#6D31B5] transition-colors"
            aria-label="SecurePay Home"
          >
            <QrCode className="w-6 h-6 text-white" />
          </Link>
          <span className="text-xl font-bold text-[#172033] tracking-tight">
            SecurePay
          </span>
          <p className="text-xs text-[#697386] mt-0.5">
            Cryptographic QR Payment Verification
          </p>
        </div>

        {/* Centered modern Sign-In card */}
        <div className="bg-white border border-[#E8E8EF] rounded-2xl shadow-elevated p-6 sm:p-8">
          <div className="mb-6 text-center">
            <h1 className="text-xl font-bold text-[#172033] tracking-tight">
              Welcome to SecurePay
            </h1>
            <p className="text-sm text-[#697386] mt-1">
              Sign in securely to continue.
            </p>
          </div>

          {displayError && (
            <div
              role="alert"
              className="mb-5 rounded-xl border border-[#DC3545]/30 bg-[#DC3545]/10 px-3.5 py-3 text-sm text-[#B02A37] space-y-2.5"
            >
              <div className="flex items-start gap-2.5">
                <AlertCircle className="w-4 h-4 mt-0.5 shrink-0 text-[#DC3545]" />
                <span>{displayError}</span>
              </div>
              {showConnectionCheck && (
                <button
                  type="button"
                  onClick={handleCheckDatabaseConnection}
                  disabled={checkingHealth}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#DC3545]/30 bg-white hover:bg-[#DC3545]/5 px-2.5 py-1 text-xs font-semibold text-[#B02A37] transition-colors disabled:opacity-60"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${checkingHealth ? 'animate-spin' : ''}`} />
                  <span>{checkingHealth ? 'Checking...' : 'Check Database Connection'}</span>
                </button>
              )}
            </div>
          )}

          {healthFeedback && (
            <div
              role="status"
              className={`mb-5 flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-xs sm:text-sm ${
                healthFeedback.type === 'success'
                  ? 'border-[#159B72]/30 bg-[#159B72]/10 text-[#117A5A]'
                  : 'border-[#D99A23]/30 bg-[#D99A23]/10 text-[#9A6B12]'
              }`}
            >
              {healthFeedback.type === 'success' ? (
                <CheckCircle2 className="w-4 h-4 mt-0.5 shrink-0 text-[#159B72]" />
              ) : (
                <AlertCircle className="w-4 h-4 mt-0.5 shrink-0 text-[#D99A23]" />
              )}
              <span>{healthFeedback.message}</span>
            </div>
          )}

          <button
            type="button"
            onClick={handleGoogleSignIn}
            disabled={redirecting}
            className="w-full inline-flex items-center justify-center gap-3 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white font-semibold text-sm py-3 px-4 shadow-sm transition-all disabled:opacity-75 disabled:cursor-not-allowed focus:outline-none focus:ring-2 focus:ring-[#5F259F]/40 focus:ring-offset-2"
          >
            {redirecting ? (
              <Loader2 className="w-5 h-5 animate-spin text-white shrink-0" />
            ) : (
              <GoogleMark />
            )}
            <span>
              {redirecting ? 'Redirecting to Google...' : 'Continue with Google'}
            </span>
          </button>

          <div className="mt-6 pt-5 border-t border-[#E8E8EF] space-y-2">
            <div className="flex items-center gap-2 text-xs text-[#697386]">
              <ShieldCheck className="w-4 h-4 text-[#5F259F] shrink-0" />
              <span>Google OpenID Connect with PKCE &amp; server-side sessions</span>
            </div>
            <div className="flex items-center gap-2 text-xs text-[#697386]">
              <Lock className="w-3.5 h-3.5 text-[#7B3FC6] shrink-0" />
              <span>Backend-enforced role routing on Neon PostgreSQL</span>
            </div>
            {slowWakeNotice && (
              <div
                role="status"
                className="flex items-center gap-2 text-xs text-[#5F259F] pt-1"
              >
                <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                <span>Waking up SecurePay server (cold start may take 20–30s)...</span>
              </div>
            )}
          </div>
        </div>

        <p className="text-center text-xs text-[#697386] mt-5">
          <Link to="/" className="hover:text-[#5F259F] font-medium transition-colors">
            ← Back to SecurePay Home
          </Link>
        </p>
      </div>
    </div>
  );
}

export default Login;
