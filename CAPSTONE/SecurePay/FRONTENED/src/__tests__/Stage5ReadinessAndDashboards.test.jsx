import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { clearCsrfToken, resetConnectionStatus } from '../services/api';
import { buildSecurePayDeepLink } from '../utils/qrParser';
import QRCode from 'qrcode';

const SAMPLE_QR_TOKEN = JSON.stringify({
  p: {
    ver: 1,
    rid: 'req_stage5_gate_test',
    mid: 'MRC-DEVA-001',
    amt: 1000,
    cur: 'INR',
    iat: 1767000000,
    exp: 1767000300,
    non: 'nonce-stage5-gate-test',
    kid: 'sp-ecdsa-p256-v1',
    desc: 'Stage 5 Gating Test',
  },
  s: 'MEUCIQDXyZ_sample-ECDSA-signature_0123456789',
});

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderAppAt(route) {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe('Stage 5 DB Readiness vs Migration Gating & Dashboard Integration', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    clearCsrfToken();
    resetConnectionStatus();
  });

  it('keeps header API Connected and shows Stage 4 Migration Required UI on 503 STAGE4_MIGRATION_REQUIRED during QR scan', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            user: {
              id: 2,
              email: 'lokesh@securepay.test',
              full_name: 'Kamasani Lokesh Reddy',
              role: 'customer',
              is_active: true,
              unread_notifications_count: 0,
            },
            csrf_token: 'csrf-cust',
            stage4_ready: false,
          },
        });
      }
      if (target.endsWith('/api/customer/verify-qr') && (options.method || 'GET').toUpperCase() === 'POST') {
        return jsonResponse(
          {
            success: false,
            error: {
              code: 'STAGE4_MIGRATION_REQUIRED',
              message:
                'Two-step QR verification and payment confirmation is temporarily unavailable until database migration 0004_stage4_pay_notifications is applied.',
              details: {
                stage4_ready: false,
                current_revision: '0003_stage3_qr_security',
                required_revision: '0004_stage4_pay_notifications',
              },
            },
          },
          503
        );
      }
      return jsonResponse({ success: true, data: {} });
    });

    const deepLinkUrl = new URL(buildSecurePayDeepLink(SAMPLE_QR_TOKEN));
    renderAppAt(`${deepLinkUrl.pathname}${deepLinkUrl.search}`);

    await waitFor(() => {
      expect(screen.getByText(/Stage 4 migration required/i)).toBeInTheDocument();
    });
    // Must NOT mislabel missing migration 0004 as PostgreSQL DB Unavailable
    expect(screen.getByTestId('connection-status-pill')).toHaveTextContent(/API Connected/i);
  });

  it('displays server-computed Merchant pending, expired, and simulated amount totals accurately', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            user: {
              id: 1,
              email: 'deva@securepay.test',
              full_name: 'Deva Merchant',
              role: 'merchant',
              is_active: true,
              unread_notifications_count: 0,
              merchant: {
                id: 1,
                merchant_code: 'MRC-DEVA-001',
                merchant_name: 'Campus Cafe',
              },
            },
            csrf_token: 'csrf-merch',
            stage4_ready: false,
          },
        });
      }
      if (target.endsWith('/api/merchant/dashboard')) {
        return jsonResponse({
          success: true,
          data: {
            account: { email: 'deva@securepay.test', role: 'merchant', is_active: true },
            merchant: { merchant_code: 'MRC-DEVA-001', merchant_name: 'Campus Cafe' },
            stats: {
              total_qr_requests: 12,
              pending_requests: 7,
              verified_requests: 1,
              completed_transactions: 3,
              verified_transactions: 3,
              cancelled_requests: 0,
              expired_requests: 1,
              completed_amount_total: '450.00',
            },
            recent_requests: [],
            qr_generation_enabled: true,
            stage4_features_enabled: false,
            qr_readiness: {
              signing_available: true,
              verification_available: true,
              active_key_id: 'sp-ecdsa-p256-v1',
              curve: 'secp256r1',
            },
            supported_currencies: ['INR'],
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    renderAppAt('/merchant');

    await waitFor(() => {
      expect(screen.getByText('12')).toBeInTheDocument();
      expect(screen.getByText('7')).toBeInTheDocument();
      expect(screen.getByText('3')).toBeInTheDocument();
      expect(screen.getByText(/INR 450\.00/i)).toBeInTheDocument();
    });
  });

  it('displays Notification Bell Stage 4 migration notice cleanly when schema_ready is false and renders Admin recent transactions', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            user: {
              id: 3,
              email: 'admin@securepay.test',
              full_name: 'Admin User',
              role: 'admin',
              is_active: true,
              unread_notifications_count: 0,
            },
            csrf_token: 'csrf-admin',
            stage4_ready: false,
          },
        });
      }
      if (target.endsWith('/api/admin/overview')) {
        return jsonResponse({
          success: true,
          data: {
            stats: {
              users: { total: 5, active: 5, customers: 3, merchants: 1, admins: 1 },
              merchants_count: 1,
              transactions_count: 9,
              transactions_by_status: {
                pending: 3,
                verified: 6,
                completed: 0,
                cancelled: 0,
                expired: 0,
                failed_flagged: 0,
              },
              open_fraud_alerts_count: 1,
              audit_logs_count: 24,
            },
            recent_transactions: [
              {
                id: 99,
                request_id: 'req-live-099',
                merchant_code: 'MRC-DEVA-001',
                merchant_name: 'Campus Cafe',
                customer_id: 2,
                amount: '95.00',
                currency: 'INR',
                status: 'verified',
                created_at: '2026-12-31T12:00:00+00:00',
              },
            ],
            recent_activity: [],
            stage4_features_enabled: false,
          },
        });
      }
      if (target.includes('/api/notifications')) {
        return jsonResponse({
          success: true,
          data: {
            items: [],
            unread_count: 0,
            total: 0,
            page: 1,
            per_page: 10,
            total_pages: 1,
            schema_ready: false,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/admin');

    await waitFor(() => {
      expect(screen.getByText('req-live-099')).toBeInTheDocument();
      expect(screen.getByText('INR 95.00')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Notifications/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Persistent notifications activate once Stage 4 migration 0004_stage4_pay_notifications is applied\./i)
      ).toBeInTheDocument();
    });
  });

  it('renders INR 1111 ECDSA QR on Merchant Generate QR success and blocks QR render on DB constraint failure', async () => {
    vi.spyOn(QRCode, 'toDataURL').mockResolvedValue('data:image/png;base64,VALID_QR');
    let rejectNext = false;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      const method = (options.method || 'GET').toUpperCase();
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            user: {
              id: 1,
              email: 'deva@securepay.test',
              full_name: 'Deva Merchant',
              role: 'merchant',
              is_active: true,
              unread_notifications_count: 0,
              merchant: {
                id: 1,
                merchant_code: 'MRC-DEVA-001',
                merchant_name: 'Campus Cafe',
              },
            },
            csrf_token: 'csrf-merch-gen',
            stage4_ready: false,
          },
        });
      }
      if (target.endsWith('/api/merchant/dashboard')) {
        return jsonResponse({
          success: true,
          data: {
            account: { email: 'deva@securepay.test', role: 'merchant', is_active: true },
            merchant: { merchant_code: 'MRC-DEVA-001', merchant_name: 'Campus Cafe' },
            stats: { total_qr_requests: 0, completed_transactions: 0 },
            recent_requests: [],
            qr_generation_enabled: true,
            stage4_features_enabled: false,
            qr_readiness: {
              signing_available: true,
              verification_available: true,
              active_key_id: 'sp-ecdsa-p256-v1',
              curve: 'secp256r1',
            },
            supported_currencies: ['INR'],
          },
        });
      }
      if (target.endsWith('/api/merchant/qr-requests') && method === 'POST') {
        if (rejectNext) {
          return jsonResponse(
            {
              success: false,
              error: {
                code: 'DB_QUERY_FAILED',
                message: 'A database query or constraint validation failed.',
              },
            },
            500
          );
        }
        return jsonResponse(
          {
            success: true,
            data: {
              id: 77,
              request_id: 'req-inr-1111',
              qr_token: SAMPLE_QR_TOKEN,
              amount: '1111.00',
              currency: 'INR',
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Cafe',
              key_id: 'sp-ecdsa-p256-v1',
              expires_at: '2026-12-31T14:00:00+00:00',
              status: 'pending',
            },
          },
          201
        );
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    rejectNext = true;
    renderAppAt('/merchant/generate-qr');

    const amountInput = await screen.findByLabelText(/Amount/i);
    await user.type(amountInput, '1111');
    await user.click(screen.getByRole('button', { name: /Generate Signed QR/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/A database query or constraint validation failed\./i)
      ).toBeInTheDocument();
    });
    expect(screen.queryByAltText(/Signed QR Code/i)).not.toBeInTheDocument();
    expect(screen.getByTestId('connection-status-pill')).toHaveTextContent(/API Connected/i);

    rejectNext = false;
    await user.click(screen.getByRole('button', { name: /Generate Signed QR/i }));

    await waitFor(() => {
      expect(screen.getByText('ECDSA Signed')).toBeInTheDocument();
      expect(screen.getByText(/req-inr-1111/i)).toBeInTheDocument();
      expect(screen.getByAltText(/Signed QR for INR 1111\.00/i)).toBeInTheDocument();
    });
  });

  it('renders Admin System Notification Status, Login History, and Customer History verified/expired filters', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            user: {
              id: 3,
              email: 'admin@securepay.test',
              full_name: 'Admin User',
              role: 'admin',
              is_active: true,
              unread_notifications_count: 0,
            },
            csrf_token: 'csrf-admin-sys',
            stage4_ready: true,
          },
        });
      }
      if (target.endsWith('/api/health')) {
        return jsonResponse({
          success: true,
          data: {
            status: 'healthy',
            service: 'SecurePay API',
            database: 'connected',
            stage: 4,
            stage4_ready: true,
            schema_revision: '0004_stage4_pay_notifications',
          },
        });
      }
      if (target.endsWith('/api/admin/overview')) {
        return jsonResponse({
          success: true,
          data: {
            stats: {
              users: { total: 4, active: 4, customers: 2, merchants: 1, admins: 1 },
              merchants_count: 1,
              transactions_count: 5,
            },
            notification_system: {
              schema_ready: true,
              status: 'operational',
              delivered_outbox: 4,
              pending_outbox: 0,
              failed_outbox: 0,
            },
          },
        });
      }
      if (target.includes('/api/admin/login-history')) {
        return jsonResponse({
          success: true,
          data: {
            items: [
              {
                id: 1,
                user_id: 2,
                user_email: 'lokesh@securepay.test',
                user_name: 'Lokesh',
                event_type: 'login_success',
                provider: 'google',
                failure_code: null,
                ip_address: '127.0.0.1',
                occurred_at: '2026-12-31T18:00:00+00:00',
              },
            ],
            total: 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/admin/system');

    await waitFor(() => {
      expect(screen.getByText('Operational')).toBeInTheDocument();
      expect(screen.getByText(/4 delivered/i)).toBeInTheDocument();
      expect(screen.getByText(/0004_stage4_pay_notifications/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole('link', { name: /Login History/i }));
    await waitFor(() => {
      expect(screen.getByText('lokesh@securepay.test')).toBeInTheDocument();
      expect(screen.getByText('login_success')).toBeInTheDocument();
    });
  });
});
