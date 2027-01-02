import { createContext, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchCurrentUser, logoutSession } from '../services/authService';
import {
  clearCsrfToken,
  invalidateApiCache,
  resetConnectionStatus,
  subscribeConnectionStatus,
  subscribeUnauthorized,
} from '../services/api';
import { AuthStatusToast } from '../components/ui/AuthStatusToast';
import { markAuthMeCompleted } from '../utils/loginPerf';
import { clearPendingReturnPath } from '../utils/returnPath';

export const AuthContext = createContext(null);

export function getDashboardPathForRole(role) {
  switch (role) {
    case 'merchant':
      return '/merchant';
    case 'customer':
      return '/customer';
    case 'admin':
      return '/admin';
    default:
      return '/login';
  }
}

function mapVerificationFailureCode(err) {
  if (!err) return 'session_creation_failed';
  if (err.code === 'REQUEST_TIMEOUT' || err.code === 'NETWORK_ERROR') {
    return 'network_timeout';
  }
  if (err.code === 'DATABASE_ERROR' || err.code === 'DATABASE_UNAVAILABLE') {
    return 'database_unavailable';
  }
  if (err.status === 401) {
    return 'session_creation_failed';
  }
  return 'google_auth_failed';
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [slowWakeNotice, setSlowWakeNotice] = useState(false);
  const [error, setError] = useState(null);
  const [connectionIssue, setConnectionIssue] = useState(null);
  const [connectionState, setConnectionState] = useState('connected');
  const [authStatusIndicator, setAuthStatusIndicator] = useState('idle');
  const inFlightRefreshRef = useRef(null);
  const lastAuthErrorRef = useRef(null);
  const lastUserIdentityRef = useRef(null);
  const indicatorTimerRef = useRef(null);
  const userRef = useRef(null);
  userRef.current = user;

  useEffect(() => {
    return subscribeConnectionStatus(({ state, issue }) => {
      setConnectionState(state);
      if (state === 'connected') {
        setConnectionIssue(null);
      } else if (issue) {
        setConnectionIssue(issue);
      }
    });
  }, []);

  useEffect(() => {
    return subscribeUnauthorized(() => {
      if (!userRef.current) return;
      lastUserIdentityRef.current = null;
      setConnectionIssue(null);
      setUser(null);
      setError('Your SecurePay session expired. Please sign in again.');
    });
  }, []);

  const clearIndicatorTimer = useCallback(() => {
    if (indicatorTimerRef.current) {
      window.clearTimeout(indicatorTimerRef.current);
      indicatorTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => clearIndicatorTimer();
  }, [clearIndicatorTimer]);

  const resetRedirectIndicator = useCallback(() => {
    clearIndicatorTimer();
    clearPendingReturnPath();
    setAuthStatusIndicator('idle');
  }, [clearIndicatorTimer]);

  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    const handlePageShow = (event) => {
      if (event.persisted) {
        resetRedirectIndicator();
      }
    };
    window.addEventListener('pageshow', handlePageShow);
    return () => window.removeEventListener('pageshow', handlePageShow);
  }, [resetRedirectIndicator]);

  const startRedirectIndicator = useCallback(() => {
    clearIndicatorTimer();
    setAuthStatusIndicator('redirecting');
    if (typeof window !== 'undefined') {
      // Safety net if external OAuth navigation is cancelled or stays on the page.
      indicatorTimerRef.current = window.setTimeout(() => {
        setAuthStatusIndicator((prev) => (prev === 'redirecting' ? 'idle' : prev));
        indicatorTimerRef.current = null;
      }, 10000);
    }
  }, [clearIndicatorTimer]);

  const refreshSession = useCallback(async () => {
    if (inFlightRefreshRef.current) {
      return inFlightRefreshRef.current;
    }

    const promise = (async () => {
      setLoading(true);
      setSlowWakeNotice(false);
      setError(null);
      lastAuthErrorRef.current = null;
      const t0 =
        typeof performance !== 'undefined' && typeof performance.now === 'function'
          ? performance.now()
          : Date.now();
      const slowTimer =
        typeof window !== 'undefined'
          ? window.setTimeout(() => setSlowWakeNotice(true), 3000)
          : null;
      try {
        const data = await fetchCurrentUser();
        const elapsedMs =
          (typeof performance !== 'undefined' && typeof performance.now === 'function'
            ? performance.now()
            : Date.now()) - t0;
        markAuthMeCompleted({
          frontendMs: elapsedMs,
          backendTiming: data?.timing || null,
        });
        const nextUser = data?.user || null;
        const nextIdentity = nextUser ? `${nextUser.id}:${nextUser.role}` : null;
        if (lastUserIdentityRef.current && lastUserIdentityRef.current !== nextIdentity) {
          invalidateApiCache();
        }
        lastUserIdentityRef.current = nextIdentity;
        setConnectionIssue(null);
        setUser(nextUser);
        return nextUser;
      } catch (err) {
        lastAuthErrorRef.current = err;
        if (err?.status === 401) {
          lastUserIdentityRef.current = null;
          setConnectionIssue(null);
          setUser(null);
          clearCsrfToken();
        } else {
          const isConnectivityError =
            err?.code !== 'STAGE4_MIGRATION_REQUIRED' &&
            err?.code !== 'QR_SIGNING_NOT_CONFIGURED' &&
            (err?.status === 503 ||
              err?.code === 'DATABASE_UNAVAILABLE' ||
              err?.code === 'DATABASE_ERROR' ||
              err?.code === 'REQUEST_TIMEOUT' ||
              err?.code === 'NETWORK_ERROR');
          const diagnosticMessage =
            err?.details?.diagnostic_message ||
            err?.message ||
            'Unable to reach the SecurePay authentication database.';

          if (isConnectivityError) {
            setConnectionIssue({
              code: err?.code || 'DATABASE_UNAVAILABLE',
              reason: err?.details?.reason || 'database_unavailable',
              message: diagnosticMessage,
            });
          }

          if (!userRef.current || !isConnectivityError) {
            lastUserIdentityRef.current = null;
            setUser(null);
            invalidateApiCache();
            setError(diagnosticMessage);
          }
        }
        return null;
      } finally {
        if (slowTimer) {
          window.clearTimeout(slowTimer);
        }
        setSlowWakeNotice(false);
        setLoading(false);
        inFlightRefreshRef.current = null;
      }
    })();

    inFlightRefreshRef.current = promise;
    return promise;
  }, []);

  const verifyCallbackSession = useCallback(async () => {
    clearIndicatorTimer();
    setAuthStatusIndicator('redirecting');
    const verifiedUser = await refreshSession();
    if (verifiedUser) {
      setAuthStatusIndicator('authenticated');
      indicatorTimerRef.current = window.setTimeout(() => {
        setAuthStatusIndicator('idle');
      }, 1500);
      return { user: verifiedUser, errorCode: null };
    }
    setAuthStatusIndicator('idle');
    return {
      user: null,
      errorCode: mapVerificationFailureCode(lastAuthErrorRef.current),
    };
  }, [clearIndicatorTimer, refreshSession]);

  useEffect(() => {
    // AuthCallback initiates its own /api/auth/me check; avoid a duplicate call there.
    if (typeof window !== 'undefined' && window.location.pathname === '/auth/callback') {
      setLoading(false);
      return;
    }
    refreshSession();
  }, [refreshSession]);

  const logout = useCallback(async () => {
    setError(null);
    setConnectionIssue(null);
    resetConnectionStatus();
    clearIndicatorTimer();
    clearPendingReturnPath();
    setAuthStatusIndicator('idle');
    lastUserIdentityRef.current = null;
    try {
      await logoutSession();
    } finally {
      invalidateApiCache();
      setUser(null);
    }
  }, [clearIndicatorTimer]);

  const clearError = useCallback(() => {
    setError(null);
    setConnectionIssue(null);
  }, []);

  const value = useMemo(
    () => ({
      user,
      loading,
      slowWakeNotice,
      error,
      connectionIssue,
      connectionState,
      isAuthenticated: Boolean(user),
      authStatusIndicator,
      startRedirectIndicator,
      resetRedirectIndicator,
      verifyCallbackSession,
      logout,
      refreshSession,
      clearError,
    }),
    [
      user,
      loading,
      slowWakeNotice,
      error,
      connectionIssue,
      connectionState,
      authStatusIndicator,
      startRedirectIndicator,
      resetRedirectIndicator,
      verifyCallbackSession,
      logout,
      refreshSession,
      clearError,
    ]
  );

  return (
    <AuthContext.Provider value={value}>
      <AuthStatusToast status={authStatusIndicator} />
      {children}
    </AuthContext.Provider>
  );
}
