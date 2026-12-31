import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { clearCsrfToken, resetConnectionStatus } from '../services/api';

const SAMPLE_PAYLOAD = {
  ver: 1,
  rid: 'req_pay_flow_0001',
  mid: 'MRC-DEVA-001',
  amt: 45000,
  cur: 'INR',
  iat: 1767000000,
  exp: 1767000300,
  non: 'nonce_pay_flow_123456',
  kid: 'sp-ecdsa-p256-v1',
  desc: 'Bookstore Order',
};
const SAMPLE_QR_RAW = JSON.stringify({ p: SAMPLE_PAYLOAD, s: 'sig-abc' });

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

describe('Customer Two-Step Pay/Cancel, Notifications & Safe History Controls', () => {
  it('shows confirmation details then Pay receipt with History link and prevents duplicate Pay clicks', async () => {
    let confirmCalls = 0;
    let resolveConfirm;
    const confirmGate = new Promise((resolve) => {
      resolveConfirm = resolve;
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-pay-ui',
            unread_notifications_count: 1,
            user: {
              id: 2,
              full_name: 'Kamasani Lokesh Reddy',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
              unread_notifications_count: 1,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/verify-qr')) {
        return jsonResponse({
          success: true,
          data: {
            verification_status: 'verified',
            confirmation_required: true,
            confirmation_token: 'chal-tok-xyz',
            challenge_expires_at: '2026-12-31T18:05:00+00:00',
            message: 'QR verified. Choose Pay or Cancel.',
            transaction: {
              id: 50,
              request_id: 'req_pay_flow_0001',
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Fresh Cafe',
              amount: '450.00',
              currency: 'INR',
              expires_at: '2026-12-31T18:05:00+00:00',
              status: 'verified',
              key_id: 'sp-ecdsa-p256-v1',
            },
          },
        });
      }
      if (target.endsWith('/api/customer/payments/confirm')) {
        confirmCalls += 1;
        const body = JSON.parse(String(options.body || '{}'));
        expect(body).toEqual({
          request_id: 'req_pay_flow_0001',
          confirmation_token: 'chal-tok-xyz',
        });
        await confirmGate;
        return jsonResponse({
          success: true,
          data: {
            payment_status: 'completed',
            idempotent: false,
            message: 'Simulated payment completed successfully.',
            transaction: {
              id: 50,
              request_id: 'req_pay_flow_0001',
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Fresh Cafe',
              amount: '450.00',
              currency: 'INR',
              completed_at: '2026-12-31T18:01:00+00:00',
              status: 'completed',
              key_id: 'sp-ecdsa-p256-v1',
            },
          },
        });
      }
      if (target.includes('/api/notifications')) {
        return jsonResponse({
          success: true,
          data: {
            items: [
              {
                id: 9,
                title: 'Simulated Payment Successful',
                message: 'Simulated payment of INR 450.00 completed.',
                event_type: 'payment_completed_customer',
                is_read: false,
                created_at: '2026-12-31T18:01:00+00:00',
              },
            ],
            unread_count: 1,
            total: 1,
            page: 1,
            per_page: 10,
            total_pages: 1,
          },
        });
      }
      throw new Error(`Unexpected fetch: ${target}`);
    });

    const user = userEvent.setup();
    renderAppAt(`/customer/scan?v=1&qr=${encodeURIComponent(SAMPLE_QR_RAW)}`);

    // Step 1 confirmation panel visible with unread badge in header
    await waitFor(() => {
      expect(screen.getByText(/QR Verified – Review & Confirm/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Campus Fresh Cafe \(MRC-DEVA-001\)/i)).toBeInTheDocument();
    expect(screen.getByText(/INR 450\.00/i)).toBeInTheDocument();
    expect(screen.getByText('req_pay_flow_0001')).toBeInTheDocument();
    expect(screen.queryByText(/^Payment Successful$/i)).not.toBeInTheDocument();
    expect(screen.getByTestId('notification-unread-badge')).toHaveTextContent('1');

    // Double clicking Pay only dispatches one request
    const payBtn = screen.getByRole('button', { name: /^Pay$/i });
    await user.click(payBtn);
    await user.click(payBtn);
    expect(confirmCalls).toBe(1);

    resolveConfirm();

    await waitFor(() => {
      expect(screen.getByText(/^Payment Successful$/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Completed \(Simulated\)/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /View Payment History/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Scan Another QR/i })).toBeInTheDocument();
  });

  it('handles Cancel action cleanly with distinct cancellation state', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-cancel-ui',
            unread_notifications_count: 0,
            user: {
              id: 2,
              full_name: 'Kamasani Lokesh Reddy',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/verify-qr')) {
        return jsonResponse({
          success: true,
          data: {
            verification_status: 'verified',
            confirmation_required: true,
            confirmation_token: 'chal-cancel-1',
            transaction: {
              id: 51,
              request_id: 'req_pay_flow_0001',
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Fresh Cafe',
              amount: '450.00',
              currency: 'INR',
              expires_at: '2026-12-31T18:05:00+00:00',
              status: 'verified',
            },
          },
        });
      }
      if (target.endsWith('/api/customer/payments/cancel')) {
        expect(JSON.parse(String(options.body || '{}'))).toEqual({
          request_id: 'req_pay_flow_0001',
          confirmation_token: 'chal-cancel-1',
        });
        return jsonResponse({
          success: true,
          data: {
            payment_status: 'cancelled',
            idempotent: false,
            message: 'Payment request cancelled. No simulated payment was completed.',
            transaction: {
              id: 51,
              request_id: 'req_pay_flow_0001',
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Fresh Cafe',
              amount: '450.00',
              currency: 'INR',
              cancelled_at: '2026-12-31T18:02:00+00:00',
              status: 'cancelled',
            },
          },
        });
      }
      if (target.includes('/api/notifications')) {
        return jsonResponse({
          success: true,
          data: { items: [], unread_count: 0, total: 0, page: 1, per_page: 10, total_pages: 1 },
        });
      }
      throw new Error(`Unexpected fetch: ${target}`);
    });

    const user = userEvent.setup();
    renderAppAt(`/customer/scan?v=1&qr=${encodeURIComponent(SAMPLE_QR_RAW)}`);

    await user.click(await screen.findByRole('button', { name: /^Cancel$/i }));
    await waitFor(() => {
      expect(screen.getByText(/^Payment Cancelled$/i)).toBeInTheDocument();
    });
    expect(
      screen.getByText(/No simulated payment was completed and this one-time QR authorization/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Payment Successful$/i)).not.toBeInTheDocument();
  });

  it('supports Clear Filters and presentation-only Hide on Customer History plus Notification Bell read actions', async () => {
    const requestedUrls = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      requestedUrls.push(target);

      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-hist-notif',
            unread_notifications_count: 1,
            user: {
              id: 2,
              full_name: 'Customer History',
              email: 'cust@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
              unread_notifications_count: 1,
            },
          },
        });
      }
      if (target.includes('/api/customer/payments') && !target.includes('/hide')) {
        return jsonResponse({
          success: true,
          data: {
            items: [
              {
                id: 70,
                request_id: 'req-hist-70',
                merchant_code: 'MRC-DEVA-001',
                merchant_name: 'Campus Store',
                amount: '99.00',
                currency: 'INR',
                status: 'completed',
                key_id: 'sp-ecdsa-p256-v1',
                completed_at: '2026-12-31T17:00:00+00:00',
              },
            ],
            total: 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        });
      }
      if (target.endsWith('/api/customer/payments/70/hide')) {
        return jsonResponse({
          success: true,
          data: { id: 70, request_id: 'req-hist-70', hidden_by_customer_at: '2026-12-31T17:05:00+00:00' },
        });
      }
      if (target.endsWith('/api/notifications/read-all') && options.method === 'POST') {
        return jsonResponse({ success: true, data: { marked_read: 1, unread_count: 0 } });
      }
      if (target.includes('/api/notifications')) {
        return jsonResponse({
          success: true,
          data: {
            items: [
              {
                id: 301,
                title: 'Simulated Payment Successful',
                message: 'Payment INR 99.00 completed.',
                is_read: false,
                created_at: '2026-12-31T17:00:00+00:00',
              },
            ],
            unread_count: 1,
            total: 1,
            page: 1,
            per_page: 10,
            total_pages: 1,
          },
        });
      }
      throw new Error(`Unexpected fetch: ${target}`);
    });

    const user = userEvent.setup();
    renderAppAt('/customer/history');

    await waitFor(() => {
      expect(screen.getByText('req-hist-70')).toBeInTheDocument();
    });

    // Clear Filters resets query inputs safely without delete button
    expect(screen.queryByRole('button', { name: /Delete Records/i })).not.toBeInTheDocument();
    const searchInput = screen.getByLabelText(/Search Request \/ Merchant/i);
    await user.type(searchInput, 'req-hist-70');
    await user.click(screen.getByRole('button', { name: /Clear Filters/i }));
    expect(searchInput).toHaveValue('');

    // Open Notifications bell and mark all read
    await user.click(screen.getByRole('button', { name: /Notifications/i }));
    expect(await screen.findByText('Simulated Payment Successful')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Mark all read/i }));
    await waitFor(() => {
      expect(screen.queryByTestId('notification-unread-badge')).not.toBeInTheDocument();
    });

    // Hide from My History leaves authoritative records untouched
    await user.click(screen.getByRole('button', { name: /Hide from My History/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Official merchant, admin, and audit records remain intact/i)
      ).toBeInTheDocument();
    });
  });

  it('provides Merchant pending cancellation & Clear Filters without destructive Admin delete controls', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-merch-ctrl',
            unread_notifications_count: 0,
            user: {
              id: 1,
              full_name: 'Merchant User',
              email: 'm@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
              merchant: { merchant_name: 'Store A', merchant_code: 'MRC-00001' },
            },
          },
        });
      }
      if (target.includes('/api/merchant/requests/req-pend-1/cancel')) {
        expect(options.method).toBe('POST');
        return jsonResponse({
          success: true,
          data: {
            status: 'cancelled',
            message: 'Pending QR request cancelled and nonce invalidated.',
          },
          message: 'Pending QR request cancelled and nonce invalidated.',
        });
      }
      if (target.includes('/api/merchant/requests')) {
        return jsonResponse({
          success: true,
          data: {
            items: [
              {
                id: 88,
                request_id: 'req-pend-1',
                merchant_code: 'MRC-00001',
                amount: '150.00',
                currency: 'INR',
                status: 'pending',
                key_id: 'sp-ecdsa-p256-v1',
                expires_at: '2026-12-31T18:10:00+00:00',
              },
            ],
            total: 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        });
      }
      throw new Error(`Unexpected fetch: ${target}`);
    });

    const user = userEvent.setup();
    renderAppAt('/merchant/requests');

    await waitFor(() => {
      expect(screen.getByText('req-pend-1')).toBeInTheDocument();
    });

    const searchBox = screen.getByLabelText(/Search Request \/ Description/i);
    await user.type(searchBox, 'req-pend');
    await user.click(screen.getByRole('button', { name: /Clear Filters/i }));
    expect(searchBox).toHaveValue('');

    await user.click(screen.getByRole('button', { name: /Cancel Request/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Pending QR request cancelled and nonce invalidated/i)
      ).toBeInTheDocument();
    });
  });
});

