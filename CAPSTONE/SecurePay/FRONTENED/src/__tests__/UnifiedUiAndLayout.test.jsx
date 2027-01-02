import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { clearCsrfToken, resetConnectionStatus } from '../services/api';

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderAppAt(route) {
  clearCsrfToken();
  resetConnectionStatus();
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe('Unified UI/UX Cleanup, Identity, Header & Layout Behavior', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
    resetConnectionStatus();
  });

  it('renders clean display name and role on Admin Overview without email, Active badge, or technical header labels', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-ui-admin',
            user: {
              id: 1,
              full_name: 'Devachary',
              email: 'devachary@example.test',
              role: 'admin',
              is_active: true,
              unread_notifications_count: 2,
            },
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
              open_fraud_alerts_count: 1,
              audit_logs_count: 10,
            },
            recent_transactions: [],
            recent_activity: [],
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/admin');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Devachary' })).toBeInTheDocument();
    });

    // Overview identity & removed technical labels
    expect(screen.queryByRole('heading', { name: /Admin Overview/i })).not.toBeInTheDocument();
    expect(screen.queryByText('devachary@example.test')).not.toBeInTheDocument();
    expect(screen.queryByText(/^Active$/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/ECDSA P-256/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/API Connected/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Google OIDC/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Role governance, audit logs, and security monitoring/i)).not.toBeInTheDocument();
    expect(screen.getAllByText(/^Admin$/).length).toBeGreaterThanOrEqual(1);

    // Compact top-right user menu: trigger has no name/email/role text, dropdown shows name + role + Sign out without email
    const header = document.querySelector('header');
    expect(within(header).queryByText('Devachary')).not.toBeInTheDocument();
    expect(within(header).queryByText('devachary@example.test')).not.toBeInTheDocument();
    expect(within(header).getByTestId('notification-unread-badge')).toHaveTextContent('2');

    await user.click(screen.getByRole('button', { name: /User menu/i }));
    const accountMenu = screen.getByRole('menu', { name: /Account menu/i });
    expect(within(accountMenu).getByText('Devachary')).toBeInTheDocument();
    expect(within(accountMenu).getByText('Admin')).toBeInTheDocument();
    expect(within(accountMenu).queryByText('devachary@example.test')).not.toBeInTheDocument();
    expect(within(accountMenu).getByRole('button', { name: /Sign out/i })).toBeInTheDocument();

    // Fixed desktop sidebar + main-content-only scroll container
    const shell = screen.getByTestId('dashboard-shell');
    const sidebar = screen.getByTestId('desktop-sidebar');
    const mainScroll = screen.getByTestId('dashboard-main-scroll');
    expect(shell.className).toContain('overflow-hidden');
    expect(sidebar.className).toContain('lg:h-full');
    expect(mainScroll.className).toContain('overflow-y-auto');
  });

  it('renders clean display name and Merchant label on Merchant Overview without email, Active badge, or P-256 badges', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-ui-merchant',
            user: {
              id: 3,
              full_name: 'Deva Chary',
              email: 'merchant@example.test',
              role: 'merchant',
              is_active: true,
              unread_notifications_count: 0,
              merchant: { merchant_code: 'MRC-00003', merchant_name: 'Campus Cafe' },
            },
          },
        });
      }
      if (target.endsWith('/api/merchant/dashboard')) {
        return jsonResponse({
          success: true,
          data: {
            account: { id: 3, full_name: 'Deva Chary', email: 'merchant@example.test', role: 'merchant', is_active: true },
            merchant: { merchant_code: 'MRC-00003', merchant_name: 'Campus Cafe' },
            stats: { total_qr_requests: 2, pending_requests: 1, completed_transactions: 1, expired_requests: 0 },
            recent_requests: [],
            qr_generation_enabled: true,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    renderAppAt('/merchant');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Deva Chary' })).toBeInTheDocument();
    });

    expect(screen.queryByRole('heading', { name: /Merchant Overview/i })).not.toBeInTheDocument();
    expect(screen.queryByText('merchant@example.test')).not.toBeInTheDocument();
    expect(screen.queryByText(/^Active$/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/P-256 Ready/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/ECDSA P-256/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Signed QR payment request and merchant management workspace/i)).not.toBeInTheDocument();
    expect(screen.getByText('MRC-00003')).toBeInTheDocument();
    expect(screen.getAllByText(/^Merchant$/).length).toBeGreaterThanOrEqual(1);
  });

  it('renders clean display name and Customer label on Customer Overview without email, Active badge, or Welcome prefix', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-ui-customer',
            user: {
              id: 13,
              full_name: 'VD Chary',
              email: 'customer@example.test',
              role: 'customer',
              is_active: true,
              unread_notifications_count: 0,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/dashboard')) {
        return jsonResponse({
          success: true,
          data: {
            account: { id: 13, full_name: 'VD Chary', email: 'customer@example.test', role: 'customer', is_active: true },
            stats: { total_scans_count: 2, completed_payments_count: 1, cancelled_payments_count: 1, login_count: 3 },
            recent_payments: [],
            qr_verification_enabled: true,
            stage4_features_enabled: true,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    renderAppAt('/customer');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'VD Chary' })).toBeInTheDocument();
    });

    expect(screen.queryByRole('heading', { name: /Welcome,/i })).not.toBeInTheDocument();
    expect(screen.queryByText('customer@example.test')).not.toBeInTheDocument();
    expect(screen.queryByText(/^Active$/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/ECDSA Active/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/QR scanning and payment verification workspace/i)).not.toBeInTheDocument();
    expect(screen.getAllByText(/^Customer$/).length).toBeGreaterThanOrEqual(1);
  });
});

