import { useEffect, useMemo, useState } from 'react';
import { Navigate } from 'react-router-dom';
import { getDashboardPathForRole } from '../context/AuthContext';
import { useAuth } from '../hooks/useAuth';
import { LoadingScreen } from '../components/LoadingScreen';
import { consumePendingReturnPath } from '../utils/returnPath';

export function AuthCallback() {
  const { user, verifyCallbackSession } = useAuth();
  const [result, setResult] = useState({ checked: false, errorCode: null });

  useEffect(() => {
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

  if (!result.checked) {
    return <LoadingScreen message="Completing Google Sign-In..." />;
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

