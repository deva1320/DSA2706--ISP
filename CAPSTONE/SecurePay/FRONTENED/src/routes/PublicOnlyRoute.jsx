import { Navigate, useLocation } from 'react-router-dom';
import { getDashboardPathForRole } from '../context/AuthContext';
import { useAuth } from '../hooks/useAuth';
import { isSafeInternalReturnPath } from '../utils/returnPath';

export function PublicOnlyRoute({ children }) {
  const { user, isAuthenticated } = useAuth();
  const location = useLocation();

  if (isAuthenticated) {
    const fromLoc = location.state?.from;
    const candidate = fromLoc
      ? `${fromLoc.pathname || ''}${fromLoc.search || ''}`
      : '';
    const target = isSafeInternalReturnPath(candidate, user.role)
      ? candidate
      : getDashboardPathForRole(user.role);
    return <Navigate to={target} replace />;
  }

  // Render public login immediately without blocking behind /api/auth/me.
  return children;
}
