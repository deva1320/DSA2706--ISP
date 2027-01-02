import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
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

describe('Stage 5 Frontend Role Workflows, Session Expiry & Ownership UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
    resetConnectionStatus();
  });

  it('redirects to /login when an active session expires with HTTP 401 on a dashboard API call', async () => {
    let dashboardCalls = 0;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-active-1',
            user: {
              id: 2,
              full_name: 'Session Tester',
              email: 'cust@securepay.test',
              role: 'customer',
              is_active: true,
              unread_notifications_count: 0,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/dashboard')) {
        dashboardCalls += 1;
        if (dashboardCalls === 1) {
          return jsonResponse({
            success: true,
            data: {
              account: { full_name: 'Session Tester', role: 'customer' },
              stats: {
                total_scans_count: 1,
                completed_payments_count: 0,
                cancelled_payments_count: 0,
                login_count: 1,
              },
              recent_payments: [],
              qr_verification_enabled: true,
            },
          });
        }
      }
      if (target.includes('/api/customer/payments')) {
        return jsonResponse(
          {
            success: false,
            error: { code: 'UNAUTHENTICATED', message: 'Session expired.' },
          },
          401
        );
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/customer');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^Session Tester$/i })).toBeInTheDocument();
    });

    await user.click(screen.getAllByRole('link', { name: /Payment History/i })[0]);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Continue with Google/i })).toBeInTheDocument();
      expect(screen.getByRole('alert')).toHaveTextContent(
        /Your SecurePay session expired\. Please sign in again\./i
      );
    });
  });

  it('redirects unknown nested role sub-routes to the role overview without rendering blank content', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-merch-sub',
            user: {
              id: 1,
              full_name: 'Merchant Nested',
              email: 'merch@securepay.test',
              role: 'merchant',
              is_active: true,
              unread_notifications_count: 0,
              merchant: {
                id: 1,
                merchant_code: 'MRC-TEST-01',
                merchant_name: 'Campus Store',
              },
            },
          },
        });
      }
      if (target.endsWith('/api/merchant/dashboard')) {
        return jsonResponse({
          success: true,
          data: {
            account: { full_name: 'Merchant Nested', role: 'merchant' },
            merchant: { merchant_code: 'MRC-TEST-01', merchant_name: 'Campus Store' },
            stats: {
              total_qr_requests: 0,
              pending_requests: 0,
              completed_transactions: 0,
              expired_requests: 0,
            },
            recent_requests: [],
            qr_generation_enabled: true,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    renderAppAt('/merchant/nonexistent-subpage');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^Merchant Nested$/i })).toBeInTheDocument();
      expect(screen.getByText(/Total QR Requests/i)).toBeInTheDocument();
    });
  });

  it('renders accurate status badges in CustomerOverview and surfaces notification action errors cleanly', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      const method = (options.method || 'GET').toUpperCase();
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-cust-ov',
            user: {
              id: 2,
              full_name: 'Badge Tester',
              email: 'badge@securepay.test',
              role: 'customer',
              is_active: true,
              unread_notifications_count: 1,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/dashboard')) {
        return jsonResponse({
          success: true,
          data: {
            account: { full_name: 'Badge Tester', role: 'customer' },
            stats: {
              total_scans_count: 2,
              completed_payments_count: 1,
              cancelled_payments_count: 0,
              login_count: 1,
            },
            recent_payments: [
              {
                id: 11,
                request_id: 'req_verified_only',
                merchant_name: 'Bookshop',
                merchant_code: 'MRC-BOOK-1',
                currency: 'INR',
                amount: '55.00',
                status: 'verified',
                verified_at: '2027-01-02T10:00:00Z',
              },
              {
                id: 12,
                request_id: 'req_completed_one',
                merchant_name: 'Cafe',
                merchant_code: 'MRC-CAFE-1',
                currency: 'INR',
                amount: '95.00',
                status: 'completed',
                completed_at: '2027-01-02T10:05:00Z',
              },
            ],
            qr_verification_enabled: true,
          },
        });
      }
      if (target.includes('/api/notifications?') && method === 'GET') {
        return jsonResponse({
          success: true,
          data: {
            schema_ready: true,
            unread_count: 1,
            items: [
              {
                id: 77,
                title: 'Payment Successful (Simulated)',
                message: 'Simulated payment INR 95.00 to Cafe succeeded.',
                is_read: false,
                created_at: '2027-01-02T10:05:00Z',
              },
            ],
          },
        });
      }
      if (target.endsWith('/api/notifications/77/read') && method === 'PATCH') {
        return jsonResponse(
          {
            success: false,
            error: { code: 'SERVER_ERROR', message: 'Could not update notification.' },
          },
          500
        );
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/customer');

    await waitFor(() => {
      expect(screen.getByText('QR Verified (Awaiting)')).toBeInTheDocument();
      expect(screen.getByText('Completed (Simulated)')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Notifications/i }));
    await waitFor(() => {
      expect(screen.getByText('Payment Successful (Simulated)')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Mark read/i }));
    await waitFor(() => {
      expect(screen.getByText(/Could not update notification\./i)).toBeInTheDocument();
    });
    expect(screen.getByText('Payment Successful (Simulated)')).toBeInTheDocument();
    expect(
      screen.getByText(/Simulated payment INR 95\.00 to Cafe succeeded\./i)
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Mark read/i })).toBeInTheDocument();
  });
});

