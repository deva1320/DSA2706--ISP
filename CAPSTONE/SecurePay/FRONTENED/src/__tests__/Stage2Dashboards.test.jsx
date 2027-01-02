import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { clearCsrfToken, resetConnectionStatus } from '../services/api';

import QRCode from 'qrcode';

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

describe('Stage 2 Role Dashboards & Admin User Conversion UI', () => {
  it('shows customer-only navigation, empty state, and blocks direct merchant URL access', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-cust',
            user: {
              id: 2,
              full_name: 'Kamasani Lokesh Reddy',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            account: {
              id: 2,
              full_name: 'Kamasani Lokesh Reddy',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
            stats: { verified_payments_count: 0, login_count: 2 },
            recent_payments: [],
            qr_verification_enabled: false,
          },
        })
      );

    renderAppAt('/merchant/generate-qr');

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /^Kamasani Lokesh Reddy$/i })).toBeInTheDocument();
      },
      { timeout: 4000 }
    );
    expect(screen.getByText(/No simulated payments yet/i)).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Generate QR/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Users & Roles/i })).not.toBeInTheDocument();
  });

  it('renders merchant Generate QR page with read-only merchant code and signs QR via backend', async () => {
    vi.spyOn(QRCode, 'toDataURL').mockResolvedValue('data:image/png;base64,FAKEQR');
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-merch',
            user: {
              id: 1,
              full_name: 'Merchant Owner',
              email: 'merchant@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
              merchant: { merchant_name: 'Campus Store', merchant_code: 'MRC-00001' },
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            merchant: { merchant_name: 'Campus Store', merchant_code: 'MRC-00001' },
            stats: { total_qr_requests: 0, verified_transactions: 0 },
            recent_requests: [],
            qr_generation_enabled: true,
            supported_currencies: ['INR'],
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            id: 101,
            request_id: 'req-abc-123',
            qr_token: '{"p":{"ver":1},"s":"sig"}',
            amount: '150.00',
            amount_minor: 15000,
            currency: 'INR',
            merchant_code: 'MRC-00001',
            merchant_name: 'Campus Store',
            key_id: 'test-p256-v1',
            issued_at: '2026-12-29T10:00:00+00:00',
            expires_at: '2026-12-29T10:05:00+00:00',
            status: 'pending',
          },
        }, 201)
      );

    const user = userEvent.setup();
    renderAppAt('/merchant/generate-qr');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Generate Payment QR/i })).toBeInTheDocument();
    });
    expect(screen.getByDisplayValue('MRC-00001')).toBeInTheDocument();

    await user.type(screen.getByLabelText(/Amount/i), '150');
    await user.click(screen.getByRole('button', { name: /Generate Signed QR/i }));

    await waitFor(
      () => {
        expect(screen.getByText(/^QR Ready$/i)).toBeInTheDocument();
      },
      { timeout: 4000 }
    );
    expect(screen.getByAltText(/Signed QR for INR 150.00/i)).toBeInTheDocument();
  });

  it('allows admin to convert Customer to Merchant with confirmation dialog and refreshes from server', async () => {
    const initialUsers = [
      {
        id: 2,
        full_name: 'Kamasani Lokesh Reddy',
        email: 'lokesh@securepay.test',
        role: 'customer',
        is_active: true,
        login_count: 1,
      },
      {
        id: 3,
        full_name: 'Voluvoju Deva Chary',
        email: 'devachary24@gmail.com',
        role: 'admin',
        is_active: true,
        login_count: 4,
      },
    ];
    const updatedUsers = [
      {
        id: 2,
        full_name: 'Kamasani Lokesh Reddy',
        email: 'lokesh@securepay.test',
        role: 'merchant',
        is_active: true,
        login_count: 1,
        merchant: { merchant_code: 'MRC-00002' },
      },
      initialUsers[1],
    ];

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-admin-live',
            user: {
              id: 3,
              full_name: 'Voluvoju Deva Chary',
              email: 'devachary24@gmail.com',
              role: 'admin',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { items: initialUsers, total: 2, page: 1, per_page: 10, total_pages: 1 },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            user: updatedUsers[0],
            previous_role: 'customer',
            new_role: 'merchant',
            revoked_sessions: 0,
          },
          message: 'Updated account role from customer to merchant.',
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { items: updatedUsers, total: 2, page: 1, per_page: 10, total_pages: 1 },
        })
      );

    const user = userEvent.setup();
    renderAppAt('/admin/users');

    await waitFor(() => {
      expect(screen.getAllByText('lokesh@securepay.test').length).toBeGreaterThan(0);
    });

    // Admin account shows Protected Admin label and no conversion button
    expect(screen.getAllByText(/Protected Admin/i).length).toBeGreaterThan(0);

    const promoteButtons = screen.getAllByRole('button', { name: /Promote to Merchant/i });
    await user.click(promoteButtons[0]);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /Confirm Role Change/i })).toBeInTheDocument();

    await user.type(screen.getByLabelText(/Audit Reason/i), 'Verified store');
    await user.click(screen.getByRole('button', { name: /^Confirm Role Change$/i }));

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/Updated lokesh@securepay.test/i);
    });

    const patchCall = fetchSpy.mock.calls.find(
      ([url, opts]) => String(url).includes('/api/admin/users/2/role') && opts?.method === 'PATCH'
    );
    expect(patchCall).toBeTruthy();
    expect(patchCall[1].headers['X-CSRF-Token']).toBe('csrf-admin-live');

    // Refreshed list now offers Convert to Customer
    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: /Convert to Customer/i }).length).toBeGreaterThan(0);
    });
  });

  it('supports mobile navigation drawer open and close', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-m',
            user: {
              id: 2,
              full_name: 'Mobile User',
              email: 'mobile@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            account: { id: 2, full_name: 'Mobile User', email: 'mobile@securepay.test', role: 'customer', email_verified: true, is_active: true },
            stats: { verified_payments_count: 0, login_count: 1 },
            recent_payments: [],
            qr_verification_enabled: false,
          },
        })
      );

    const user = userEvent.setup();
    renderAppAt('/customer');

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Open navigation menu/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Open navigation menu/i }));
    expect(screen.getByRole('button', { name: /Close navigation menu/i })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Close navigation menu/i }));
  });

  it('renders loading state, accurate live Admin statistics, and genuine zero categories', async () => {
    let resolveOverview;
    const pendingOverview = new Promise((resolve) => {
      resolveOverview = resolve;
    });

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-admin-stats',
            user: {
              id: 3,
              full_name: 'Kathi Rakesh',
              email: 'rakesh@securepay.test',
              role: 'admin',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      .mockImplementationOnce(() => pendingOverview);

    renderAppAt('/admin');

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /^Kathi Rakesh$/i })).toBeInTheDocument();
      },
      { timeout: 4000 }
    );
    expect(screen.queryByTestId('connection-status-pill')).not.toBeInTheDocument();

    resolveOverview(
      jsonResponse({
        success: true,
        data: {
          stats: {
            users: { total: 4, active: 4, customers: 2, merchants: 1, admins: 1 },
            merchants_count: 1,
            transactions_count: 3,
            open_fraud_alerts_count: 0,
            audit_logs_count: 11,
          },
        },
      })
    );

    await waitFor(() => {
      expect(screen.getByText('4')).toBeInTheDocument();
    });
    expect(screen.getByText('4 active')).toBeInTheDocument();
    expect(screen.getByText('2 customer(s)')).toBeInTheDocument();
    expect(screen.getByText('0')).toBeInTheDocument();
    expect(screen.getByText('11')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
  });

  it('never masks Admin overview API/database failure as zero values and recovers on retry', async () => {
    const unavailablePayload = jsonResponse(
      {
        success: false,
        error: {
          code: 'DATABASE_UNAVAILABLE',
          message: 'PostgreSQL is temporarily unavailable.',
          details: {
            reason: 'connection_timeout',
            diagnostic_message: 'Connection to PostgreSQL timed out.',
          },
        },
      },
      503
    );

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-admin-fail',
            user: {
              id: 3,
              full_name: 'Kathi Rakesh',
              email: 'rakesh@securepay.test',
              role: 'admin',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      // dashboardService performs 1 bounded GET retry, so both attempts fail with 503
      .mockResolvedValueOnce(unavailablePayload.clone())
      .mockResolvedValueOnce(unavailablePayload.clone())
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            stats: {
              users: { total: 0, active: 0, customers: 0, merchants: 0, admins: 0 },
              merchants_count: 0,
              transactions_count: 0,
              open_fraud_alerts_count: 0,
              audit_logs_count: 0,
            },
          },
        })
      );

    const user = userEvent.setup();
    renderAppAt('/admin');

    await waitFor(
      () => {
        expect(screen.getByText(/Admin Statistics Unavailable/i)).toBeInTheDocument();
      },
      { timeout: 4000 }
    );
    expect(screen.queryByText('Total Accounts')).not.toBeInTheDocument();
    expect(screen.getByTestId('connection-status-pill')).toHaveTextContent(/Connection Unavailable/i);

    await user.click(screen.getByRole('button', { name: /Retry Loading Statistics/i }));

    await waitFor(() => {
      expect(screen.getByText('Total Accounts')).toBeInTheDocument();
    });
    expect(screen.getByText('0 active')).toBeInTheDocument();
    expect(screen.queryByTestId('connection-status-pill')).not.toBeInTheDocument();
  });

  it('shows clean readiness status without technical key IDs and surfaces server warnings when unavailable', async () => {
    const sharedReadiness = {
      signing_available: true,
      verification_available: true,
      active_key_id: 'sp-ecdsa-p256-v1',
      algorithm: 'ECDSA-SHA256',
      curve: 'secp256r1',
      status: 'ready',
      reason: null,
    };

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-c-ready',
            user: {
              id: 2,
              full_name: 'Kamasani Lokesh Reddy',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            account: {
              id: 2,
              full_name: 'Kamasani Lokesh Reddy',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
            stats: { verified_payments_count: 1, cancelled_payments_count: 0, login_count: 3 },
            recent_payments: [],
            qr_verification_enabled: true,
            qr_readiness: sharedReadiness,
          },
        })
      );

    renderAppAt('/customer');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^Kamasani Lokesh Reddy$/i })).toBeInTheDocument();
    });
    expect(screen.queryByText(/sp-ecdsa-p256-v1/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/ECDSA Active/i)).not.toBeInTheDocument();

    // Merchant dashboard with signing_available=false must surface warning without technical jargon
    vi.restoreAllMocks();
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-m-pending',
            user: {
              id: 1,
              full_name: 'Merchant Owner',
              email: 'merchant@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
              merchant: { merchant_name: 'Campus Store', merchant_code: 'MRC-00001' },
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            account: {
              id: 1,
              full_name: 'Merchant Owner',
              email: 'merchant@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
            },
            merchant: { merchant_name: 'Campus Store', merchant_code: 'MRC-00001' },
            stats: { total_qr_requests: 0, verified_transactions: 0 },
            recent_requests: [],
            qr_generation_enabled: false,
            key_id: 'sp-ecdsa-p256-v1',
            qr_readiness: {
              signing_available: false,
              verification_available: false,
              active_key_id: 'sp-ecdsa-p256-v1',
              algorithm: 'ECDSA-SHA256',
              curve: 'secp256r1',
              status: 'unavailable',
              reason: 'QR signing key is not configured on the server.',
            },
          },
        })
      );

    renderAppAt('/merchant');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^Merchant Owner$/i })).toBeInTheDocument();
    });
    expect(screen.queryByText('P-256 Ready')).not.toBeInTheDocument();
    expect(
      screen.getByText(/QR signing key is not configured on the server\./i)
    ).toBeInTheDocument();
  });

  it('shows Unavailable state rather than masked zeros when Customer dashboard API fails', async () => {
    const unavailablePayload = jsonResponse(
      {
        success: false,
        error: {
          code: 'DATABASE_UNAVAILABLE',
          message: 'PostgreSQL is temporarily unavailable.',
        },
      },
      503
    );

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-c-down',
            user: {
              id: 2,
              full_name: 'Kamasani Lokesh Reddy',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      .mockResolvedValueOnce(unavailablePayload.clone())
      .mockResolvedValueOnce(unavailablePayload.clone());

    renderAppAt('/customer');

    await waitFor(() => {
      expect(screen.getByText(/Account Summary Unavailable/i)).toBeInTheDocument();
    });
    expect(screen.queryByText('Total QR Scans')).not.toBeInTheDocument();
  });

  it('reconciles verified request_id, merchant_code, and amount in Merchant Requests and Customer History', async () => {
    const sharedTx = {
      id: 77,
      request_id: 'req-reconcile-77',
      merchant_code: 'MRC-DEVA-001',
      merchant_name: 'Deva Store',
      amount: '125.75',
      currency: 'INR',
      status: 'verified',
      key_id: 'sp-ecdsa-p256-v1',
      expires_at: '2026-12-30T16:30:00+00:00',
      verified_at: '2026-12-30T16:25:00+00:00',
    };

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-m-rec',
            user: {
              id: 1,
              full_name: 'Merchant Owner',
              email: 'deva@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
              merchant: { merchant_name: 'Deva Store', merchant_code: 'MRC-DEVA-001' },
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { items: [sharedTx], total: 1, page: 1, per_page: 15, total_pages: 1 },
        })
      );

    renderAppAt('/merchant/requests');

    await waitFor(() => {
      expect(screen.getByText('req-reconcile-77')).toBeInTheDocument();
    });
    expect(screen.getByText('MRC-DEVA-001')).toBeInTheDocument();
    expect(screen.queryByText('sp-ecdsa-p256-v1')).not.toBeInTheDocument();
    expect(screen.getByText('INR 125.75')).toBeInTheDocument();

    vi.restoreAllMocks();
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-c-rec',
            user: {
              id: 2,
              full_name: 'Customer One',
              email: 'lokesh@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { items: [sharedTx], total: 1, page: 1, per_page: 15, total_pages: 1 },
        })
      );

    renderAppAt('/customer/history');

    await waitFor(() => {
      expect(screen.getByText('req-reconcile-77')).toBeInTheDocument();
    });
    expect(screen.getByText('MRC-DEVA-001')).toBeInTheDocument();
    expect(screen.queryByText('sp-ecdsa-p256-v1')).not.toBeInTheDocument();
    expect(screen.getByText('INR 125.75')).toBeInTheDocument();
  });
});
