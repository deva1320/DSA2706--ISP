import { useCallback, useEffect, useState } from 'react';
import { Activity, Bell, Database, RefreshCw, ShieldCheck } from 'lucide-react';
import { fetchHealth } from '../../services/authService';
import { fetchAdminOverview } from '../../services/dashboardService';
import { PageHeader } from '../../components/ui/PageHeader';
import { StatCard } from '../../components/ui/StatCard';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';

export function AdminSystemOverview() {
  const [health, setHealth] = useState(null);
  const [stats, setStats] = useState(null);
  const [notificationSystem, setNotificationSystem] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async ({ forceRefresh = false, signal } = {}) => {
    setLoading(true);
    setError('');
    try {
      const [healthData, overviewData] = await Promise.all([
        fetchHealth({ signal }),
        fetchAdminOverview({ forceRefresh, signal }),
      ]);
      setHealth(healthData);
      setStats(overviewData.stats);
      setNotificationSystem(overviewData.notification_system || null);
    } catch (err) {
      if (err?.code !== 'REQUEST_ABORTED') {
        setError(err?.message || 'Unable to load system status.');
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    load({ signal: controller.signal });
    return () => controller.abort();
  }, [load]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="System Overview"
        description="Live backend health check and Neon PostgreSQL table counts."
        action={
          <button
            type="button"
            disabled={loading}
            onClick={() => load({ forceRefresh: true })}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 active:scale-[0.99] text-slate-700 text-sm font-medium px-3.5 py-2 transition-all disabled:opacity-60"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            <span>{loading ? 'Checking...' : 'Refresh'}</span>
          </button>
        }
      />
      <FeedbackBanner type="error" message={error} onDismiss={() => setError('')} />

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          icon={Activity}
          label="API Health"
          value={health?.status === 'healthy' ? 'Healthy' : loading ? 'Checking...' : 'Unavailable'}
          caption={health?.service || 'SecurePay API'}
          accent="emerald"
        />
        <StatCard
          icon={Database}
          label="Neon PostgreSQL"
          value={health?.database === 'connected' ? 'Connected' : loading ? 'Checking...' : 'Disconnected'}
          caption={
            health?.schema_revision
              ? `Schema: ${health.schema_revision}${health.stage4_ready ? ' · Stage 4 ready' : ' · Stage 4 pending'}`
              : 'SSL + Psycopg 3 pool'
          }
          accent="purple"
        />
        <StatCard
          icon={Bell}
          label="Notification System"
          value={
            notificationSystem?.schema_ready
              ? notificationSystem.status === 'degraded'
                ? 'Outbox Retry Needed'
                : 'Operational'
              : loading
              ? 'Checking...'
              : 'Migration 0004 Pending'
          }
          caption={
            notificationSystem?.schema_ready
              ? `${notificationSystem.delivered_outbox} delivered · ${notificationSystem.pending_outbox} pending · ${notificationSystem.failed_outbox} failed`
              : 'Outbox activates after Stage 4 migration'
          }
          accent={notificationSystem?.schema_ready ? 'emerald' : 'amber'}
        />
        <StatCard
          icon={ShieldCheck}
          label="Registered Merchants"
          value={stats?.merchants_count ?? '—'}
          caption={`${stats?.users?.total ?? '—'} total user accounts · ECDSA P-256`}
          accent="slate"
        />
      </div>
    </div>
  );
}
export default AdminSystemOverview;

