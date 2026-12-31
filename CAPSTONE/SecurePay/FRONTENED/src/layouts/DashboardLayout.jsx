import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { NavLink } from 'react-router-dom';
import {
  Bell,
  Check,
  CheckCheck,
  ChevronDown,
  Loader2,
  LogOut,
  Menu,
  QrCode,
  ShieldCheck,
  WifiOff,
  X,
} from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { ROLE_NAVIGATION } from '../components/RoleNavConfig';
import { FeedbackBanner } from '../components/ui/FeedbackBanner';
import { formatRoleLabel } from '../components/ui/StatusBadge';
import { prefetchRoleChunks, prefetchRouteChunk } from '../routes/routePrefetch';
import {
  fetchNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from '../services/dashboardService';

function DashboardLayoutComponent({ title, subtitle, children }) {
  const {
    user,
    logout,
    connectionIssue,
    connectionState,
    refreshSession,
    loading: authLoading,
  } = useAuth();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [notifications, setNotifications] = useState([]);
  const [unreadCount, setUnreadCount] = useState(
    () => Number(user?.unread_notifications_count || 0)
  );
  const [notificationsLoading, setNotificationsLoading] = useState(false);
  const [notificationsError, setNotificationsError] = useState('');
  const [notificationsSchemaReady, setNotificationsSchemaReady] = useState(true);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const topMenusRef = useRef(null);

  useEffect(() => {
    setUnreadCount(Number(user?.unread_notifications_count || 0));
    if (!user) {
      setNotifications([]);
      setNotificationsOpen(false);
    }
  }, [user]);

  const loadNotifications = useCallback(async ({ forceRefresh = true } = {}) => {
    if (!user) return;
    setNotificationsLoading(true);
    setNotificationsError('');
    try {
      const data = await fetchNotifications({ perPage: 10, forceRefresh });
      setNotifications(data?.items || []);
      setUnreadCount(Number(data?.unread_count ?? 0));
      setNotificationsSchemaReady(data?.schema_ready !== false);
    } catch (err) {
      if (err?.code !== 'REQUEST_ABORTED') {
        setNotificationsError(err?.message || 'Unable to load notifications.');
      }
    } finally {
      setNotificationsLoading(false);
    }
  }, [user]);

  useEffect(() => {
    if (!user) return undefined;
    const handleNotifEvent = () => {
      loadNotifications({ forceRefresh: true });
    };
    window.addEventListener('securepay:notifications-updated', handleNotifEvent);
    const intervalId = window.setInterval(() => {
      if (typeof document === 'undefined' || document.visibilityState === 'visible') {
        loadNotifications({ forceRefresh: true });
      }
    }, 30_000);
    return () => {
      window.removeEventListener('securepay:notifications-updated', handleNotifEvent);
      window.clearInterval(intervalId);
    };
  }, [user, loadNotifications]);

  async function handleToggleNotifications() {
    const nextOpen = !notificationsOpen;
    setNotificationsOpen(nextOpen);
    setUserMenuOpen(false);
    if (nextOpen) {
      await loadNotifications({ forceRefresh: true });
    }
  }

  async function handleMarkRead(notificationId) {
    try {
      const res = await markNotificationRead(notificationId);
      setNotifications((prev) =>
        prev.map((n) => (n.id === notificationId ? res.notification : n))
      );
      setUnreadCount(Number(res.unread_count ?? 0));
    } catch {
      // Keep UI state consistent; next open/poll syncs.
    }
  }

  async function handleMarkAllRead() {
    try {
      await markAllNotificationsRead();
      const nowIso = new Date().toISOString();
      setNotifications((prev) =>
        prev.map((n) => ({ ...n, is_read: true, read_at: n.read_at || nowIso }))
      );
      setUnreadCount(0);
    } catch {
      // Keep UI state consistent; next open/poll syncs.
    }
  }

  const navItems = useMemo(() => ROLE_NAVIGATION[user?.role] || [], [user?.role]);
  const initials = useMemo(
    () =>
      (user?.full_name || user?.email || 'SP')
        .split(' ')
        .filter(Boolean)
        .slice(0, 2)
        .map((part) => part[0].toUpperCase())
        .join(''),
    [user?.email, user?.full_name]
  );

  useEffect(() => {
    return prefetchRoleChunks(user?.role);
  }, [user?.role]);

  useEffect(() => {
    if (!notificationsOpen && !userMenuOpen) return undefined;
    function handlePointerDown(event) {
      if (topMenusRef.current && !topMenusRef.current.contains(event.target)) {
        setNotificationsOpen(false);
        setUserMenuOpen(false);
      }
    }
    function handleKeyDown(event) {
      if (event.key === 'Escape') {
        setNotificationsOpen(false);
        setUserMenuOpen(false);
      }
    }
    document.addEventListener('mousedown', handlePointerDown);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [notificationsOpen, userMenuOpen]);

  const handleLogout = useCallback(async () => {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await logout();
    } finally {
      setLoggingOut(false);
    }
  }, [loggingOut, logout]);

  const renderSidebarContent = (showCloseButton = false) => (
    <div className="flex flex-col h-full bg-[#111827] text-slate-200 select-none">
      {/* Brand header */}
      <div className="flex items-center justify-between px-5 h-16 border-b border-[#1F2937]">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-[#5F259F] flex items-center justify-center shadow-sm">
            <QrCode className="w-5 h-5 text-white" />
          </div>
          <div>
            <span className="font-semibold text-white tracking-tight text-base block leading-tight">
              SecurePay
            </span>
            <span className="text-[11px] text-slate-400 uppercase tracking-wider font-medium">
              QR Verification
            </span>
          </div>
        </div>
        {showCloseButton && (
          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            className="lg:hidden text-slate-400 hover:text-white p-1 rounded-md focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
            aria-label="Close navigation menu"
          >
            <X className="w-5 h-5" />
          </button>
        )}
      </div>

      {/* Role indicator */}
      <div className="px-4 pt-5 pb-2">
        <div className="px-3 py-2 rounded-lg bg-[#1F2937] border border-[#374151]/60 flex items-center justify-between gap-2">
          <span className="text-xs text-slate-400 font-medium">Role</span>
          <span className="text-xs font-semibold text-white bg-[#5F259F]/30 border border-[#7B3FC6]/50 px-2.5 py-0.5 rounded-full truncate">
            {formatRoleLabel(user?.role)}
          </span>
        </div>
      </div>

      {/* Navigation */}
      <nav className="flex-1 px-3 py-3 space-y-1 overflow-y-auto" aria-label="Primary">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.id}
              to={item.to}
              end={Boolean(item.end)}
              onMouseEnter={() => prefetchRouteChunk(item.to)}
              onFocus={() => prefetchRouteChunk(item.to)}
              onPointerDown={() => prefetchRouteChunk(item.to)}
              onClick={() => setSidebarOpen(false)}
              className={({ isActive }) =>
                `flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F] ${
                  isActive
                    ? 'bg-[#5F259F] text-white shadow-sm'
                    : 'text-slate-300 hover:bg-[#1F2937] hover:text-white'
                }`
              }
            >
              <Icon className="w-4 h-4 shrink-0" />
              <span className="truncate">{item.label}</span>
            </NavLink>
          );
        })}
      </nav>

      {/* Bottom status & sign out */}
      <div className="p-4 border-t border-[#1F2937] space-y-3">
        <div className="flex items-center gap-2 text-xs text-slate-400 px-2">
          <ShieldCheck className="w-4 h-4 text-[#159B72] shrink-0" />
          <span>Google OIDC &amp; RBAC Active</span>
        </div>
        <button
          type="button"
          onClick={handleLogout}
          disabled={loggingOut}
          className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-sm font-medium text-slate-200 bg-[#1F2937] hover:bg-[#374151] active:scale-[0.99] transition-all disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
        >
          {loggingOut ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : (
            <LogOut className="w-4 h-4" />
          )}
          <span>{loggingOut ? 'Signing out...' : 'Sign out'}</span>
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-[#F7F7FA] flex overflow-x-hidden">
      {/* Desktop sidebar */}
      <aside className="hidden lg:block lg:w-64 lg:shrink-0 lg:sticky lg:top-0 lg:h-screen">
        {renderSidebarContent(false)}
      </aside>

      {/* Mobile drawer */}
      {sidebarOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div
            className="fixed inset-0 bg-slate-900/50 backdrop-blur-xs"
            onClick={() => setSidebarOpen(false)}
          />
          <aside className="relative z-50 w-64 max-w-[80vw] h-full shadow-xl">
            {renderSidebarContent(true)}
          </aside>
        </div>
      )}

      {/* Main content area */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Top bar */}
        <header className="sticky top-0 z-20 h-16 bg-white border-b border-[#E8E8EF] px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              className="lg:hidden p-2 -ml-2 rounded-lg text-[#697386] hover:bg-[#F3EAFE] hover:text-[#5F259F] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
              aria-label="Open navigation menu"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="min-w-0">
              <div className="flex items-center gap-2.5">
                <h1 className="text-lg font-semibold text-[#172033] truncate">
                  {title}
                </h1>
                <span className="hidden sm:inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-[#F3EAFE] text-[#5F259F]">
                  ECDSA P-256
                </span>
              </div>
              {subtitle && (
                <p className="text-xs text-[#697386] truncate hidden sm:block">
                  {subtitle}
                </p>
              )}
            </div>
          </div>

          <div ref={topMenusRef} className="flex items-center gap-2 sm:gap-3">
            {/* Compact connection status indicator */}
            <div
              data-testid="connection-status-pill"
              title={
                connectionState === 'unavailable'
                  ? connectionIssue?.message || 'Database connection unavailable'
                  : connectionState === 'retrying'
                  ? 'Reconnecting to database...'
                  : 'API session reachable; check panels for data load status'
              }
              className={`hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-medium transition-colors ${
                connectionState === 'unavailable'
                  ? 'bg-rose-50 text-rose-700 border-rose-200'
                  : connectionState === 'retrying'
                  ? 'bg-amber-50 text-amber-800 border-amber-200'
                  : 'bg-emerald-50 text-emerald-700 border-emerald-200'
              }`}
            >
              {connectionState === 'retrying' ? (
                <Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" />
              ) : connectionState === 'unavailable' ? (
                <WifiOff className="w-3 h-3" aria-hidden="true" />
              ) : (
                <span className="w-2 h-2 rounded-full bg-emerald-500" aria-hidden="true" />
              )}
              <span>
                {connectionState === 'unavailable'
                  ? 'DB Unavailable'
                  : connectionState === 'retrying'
                  ? 'Reconnecting...'
                  : 'API Connected'}
              </span>
            </div>

            {/* Role-scoped persistent notifications */}
            <div className="relative">
              <button
                type="button"
                onClick={handleToggleNotifications}
                className="relative p-2 rounded-lg text-[#697386] hover:text-[#5F259F] hover:bg-[#F3EAFE]/60 border border-transparent hover:border-[#7B3FC6]/20 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
                aria-label="Notifications"
              >
                <Bell className="w-5 h-5" />
                {unreadCount > 0 && (
                  <span
                    data-testid="notification-unread-badge"
                    className="absolute -top-0.5 -right-0.5 min-w-[18px] h-[18px] px-1 rounded-full bg-[#5F259F] text-white text-[10px] font-bold flex items-center justify-center shadow-2xs"
                  >
                    {unreadCount > 99 ? '99+' : unreadCount}
                  </span>
                )}
              </button>
              {notificationsOpen && (
                <div
                  role="region"
                  aria-label="Notifications panel"
                  className="absolute right-0 mt-2 w-80 sm:w-96 bg-white border border-[#E8E8EF] rounded-xl shadow-lg z-30 overflow-hidden"
                >
                  <div className="px-4 py-3 border-b border-[#E8E8EF] flex items-center justify-between gap-2 bg-[#F7F7FA]">
                    <div>
                      <p className="text-xs font-semibold text-[#172033]">
                        Notifications
                      </p>
                      <p className="text-[11px] text-[#697386]">
                        {unreadCount} unread
                      </p>
                    </div>
                    {unreadCount > 0 && (
                      <button
                        type="button"
                        onClick={handleMarkAllRead}
                        className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#5F259F] hover:text-[#4B168C]"
                      >
                        <CheckCheck className="w-3.5 h-3.5" />
                        <span>Mark all read</span>
                      </button>
                    )}
                  </div>

                  <div className="max-h-80 overflow-y-auto divide-y divide-[#E8E8EF]">
                    {notificationsLoading && notifications.length === 0 ? (
                      <div className="p-4 flex items-center justify-center gap-2 text-xs text-[#697386]">
                        <Loader2 className="w-4 h-4 animate-spin text-[#5F259F]" />
                        <span>Loading notifications...</span>
                      </div>
                    ) : notificationsError ? (
                      <div className="p-4 text-xs text-rose-600">{notificationsError}</div>
                    ) : notifications.length === 0 ? (
                      <div className="p-4 text-xs text-[#697386]">
                        {!notificationsSchemaReady
                          ? 'Persistent notifications activate once Stage 4 migration 0004_stage4_pay_notifications is applied.'
                          : 'No notifications yet. Payment completions, cancellations, and security alerts appear here.'}
                      </div>
                    ) : (
                      notifications.map((item) => (
                        <div
                          key={item.id}
                          className={`p-3.5 text-xs space-y-1 ${
                            item.is_read ? 'bg-white' : 'bg-[#F3EAFE]/35'
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="font-semibold text-[#172033]">
                              {item.title}
                            </span>
                            {!item.is_read && (
                              <button
                                type="button"
                                onClick={() => handleMarkRead(item.id)}
                                className="inline-flex items-center gap-0.5 text-[11px] font-medium text-[#5F259F] hover:underline shrink-0"
                              >
                                <Check className="w-3 h-3" />
                                <span>Mark read</span>
                              </button>
                            )}
                          </div>
                          <p className="text-[#697386] leading-relaxed">{item.message}</p>
                          <p className="text-[10px] text-slate-400">
                            {item.created_at
                              ? new Date(item.created_at).toLocaleString()
                              : ''}
                          </p>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* User menu */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setUserMenuOpen((prev) => !prev);
                  setNotificationsOpen(false);
                }}
                className="flex items-center gap-2.5 pl-2 pr-2.5 py-1.5 rounded-lg border border-[#E8E8EF] bg-white hover:bg-[#F7F7FA] transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5F259F]"
                aria-label="User menu"
              >
                {user?.profile_picture ? (
                  <img
                    src={user.profile_picture}
                    alt={user.full_name || 'User avatar'}
                    referrerPolicy="no-referrer"
                    className="w-7 h-7 rounded-full object-cover"
                  />
                ) : (
                  <span className="w-7 h-7 rounded-full bg-[#5F259F] text-white text-xs font-semibold flex items-center justify-center">
                    {initials}
                  </span>
                )}
                <span className="hidden md:block text-left">
                  <span className="block text-xs font-semibold text-slate-800 leading-tight">
                    {user?.full_name || user?.email}
                  </span>
                  <span className="block text-[11px] text-slate-500 leading-tight">
                    {formatRoleLabel(user?.role)}
                  </span>
                </span>
                <ChevronDown className="w-4 h-4 text-slate-400" />
              </button>

              {userMenuOpen && (
                <div className="absolute right-0 mt-2 w-60 bg-white border border-slate-200 rounded-xl shadow-lg py-2 z-30">
                  <div className="px-4 py-2 border-b border-slate-100">
                    <p className="text-sm font-semibold text-slate-900 truncate">
                      {user?.full_name || 'SecurePay User'}
                    </p>
                    <p className="text-xs text-slate-500 truncate">{user?.email}</p>
                  </div>
                  <button
                    type="button"
                    onClick={handleLogout}
                    disabled={loggingOut}
                    className="w-full flex items-center gap-2 px-4 py-2 text-sm text-rose-600 hover:bg-rose-50 transition-colors disabled:opacity-60"
                  >
                    {loggingOut ? (
                      <Loader2 className="w-4 h-4 animate-spin" />
                    ) : (
                      <LogOut className="w-4 h-4" />
                    )}
                    <span>{loggingOut ? 'Signing out...' : 'Sign out'}</span>
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Page body */}
        <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-6xl w-full mx-auto">
          {connectionIssue && (
            <div className="mb-4">
              <FeedbackBanner
                type="error"
                message={connectionIssue.message}
                onRetry={() => refreshSession()}
                retrying={authLoading}
              />
            </div>
          )}
          {children}
        </main>
      </div>
    </div>
  );
}

export const DashboardLayout = memo(DashboardLayoutComponent);
