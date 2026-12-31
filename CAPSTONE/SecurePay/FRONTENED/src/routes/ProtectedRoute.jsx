import { Link, Navigate, useLocation } from 'react-router-dom';
import { RefreshCw, WifiOff } from 'lucide-react';
import { getDashboardPathForRole } from '../context/AuthContext';
import { useAuth } from '../hooks/useAuth';
import { LoadingScreen } from '../components/LoadingScreen';

export function ProtectedRoute({ allowedRoles, children }) {
  const { user, loading, isAuthenticated, connectionIssue, refreshSession } = useAuth();
  const location = useLocation();

  if (loading && !user) {
    return <LoadingScreen />;
  }

  if (!isAuthenticated && connectionIssue) {
    return (
      <div className="min-h-screen bg-[#F7F7FA] flex items-center justify-center p-4">
        <div
          role="alert"
          className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card max-w-md w-full p-6 sm:p-7 text-center space-y-4"
        >
          <div className="w-11 h-11 rounded-xl bg-[#D99A23]/12 text-[#D99A23] flex items-center justify-center mx-auto">
            <WifiOff className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-lg font-semibold text-[#172033]">
              Database Connection Unavailable
            </h2>
            <p className="text-sm text-[#697386] mt-1.5">
              {connectionIssue.message}
            </p>
          </div>
          <div className="flex flex-col sm:flex-row gap-2.5 justify-center pt-1">
            <button
              type="button"
              onClick={() => refreshSession()}
              disabled={loading}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-medium px-4 py-2.5 transition-colors disabled:opacity-60"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
              <span>{loading ? 'Retrying...' : 'Retry Connection'}</span>
            </button>
            <Link
              to="/login"
              className="inline-flex items-center justify-center rounded-xl border border-[#E8E8EF] bg-white hover:bg-[#F7F7FA] text-[#172033] text-sm font-medium px-4 py-2.5 transition-colors"
            >
              Back to Sign In
            </Link>
          </div>
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return <Navigate to={getDashboardPathForRole(user.role)} replace />;
  }

  return children;
}

