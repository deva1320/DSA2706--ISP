import { useEffect, useMemo, useState } from 'react';
import { Navigate } from 'react-router-dom';
import { getDashboardPathForRole } from '../context/AuthContext';
import { useAuth } from '../hooks/useAuth';
import { LoadingScreen } from '../components/LoadingScreen';
import { prefetchRouteChunk } from '../routes/routePrefetch';
import { prefetchDashboardForRoute } from '../services/dashboardService';
import { markCallbackStarted } from '../utils/loginPerf';
import { consumePendingReturnPath } from '../utils/returnPath';

export function AuthCallback() {
  const { user, slowWakeNotice, verifyCallbackSession } = useAuth();
  const [result, setResult] = useState({ checked: false, errorCode: null });

  useEffect(() => {
    markCallbackStarted();
    let active = true;
    async function completeAuth() {
      const outcome = await verifyCallbackSession();
      if (active) {
        setResult({ checked: true, errorCode: outcome?.errorCode || null });
      }
    }
    completeAuth();
    return () => {
      active = false;
    };
  }, [verifyCallbackSession]);

  const destination = useMemo(() => {
    if (!user) return null;
    return consumePendingReturnPath(user.role) || getDashboardPathForRole(user.role);
  }, [user]);

  useEffect(() => {
    if (!destination) return;
    prefetchRouteChunk(destination);
    prefetchDashboardForRoute(destination);
  }, [destination]);

  if (!result.checked) {
    return (
      <LoadingScreen
        message={
          slowWakeNotice
            ? 'Waking up SecurePay server and verifying your Google session...'
            : 'Completing Google Sign-In...'
        }
      />
    );
  }

  if (user && destination) {
    return <Navigate to={destination} replace />;
  }

  return (
    <Navigate
      to={`/login?error=${encodeURIComponent(result.errorCode || 'session_creation_failed')}`}
      replace
    />
  );
}

