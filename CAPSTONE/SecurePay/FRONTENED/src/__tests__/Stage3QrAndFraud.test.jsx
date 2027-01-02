import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import QRCode from 'qrcode';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { clearCsrfToken } from '../services/api';

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderAppAt(route) {
  clearCsrfToken();
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe('Stage 3 Core Security UIs & Navigation Performance', () => {
  it('validates merchant QR form, prevents duplicate submit, and preserves input on error', async () => {
    vi.spyOn(QRCode, 'toDataURL').mockResolvedValue('data:image/png;base64,OK');
    let resolvePost;
    const pendingPost = new Promise((resolve) => {
      resolvePost = resolve;
    });

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-m1',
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
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            merchant: { merchant_name: 'Store A', merchant_code: 'MRC-00001' },
            stats: { total_qr_requests: 0, verified_transactions: 0 },
            recent_requests: [],
            qr_generation_enabled: true,
            supported_currencies: ['INR'],
          },
        })
      )
      .mockImplementationOnce(() => pendingPost);

    const user = userEvent.setup();
    renderAppAt('/merchant/generate-qr');

    await waitFor(() => {
      expect(screen.getByLabelText(/Amount/i)).toBeInTheDocument();
    });

    // Rejects invalid amount locally
    await user.type(screen.getByLabelText(/Amount/i), '-50');
    await user.click(screen.getByRole('button', { name: /Generate Signed QR/i }));
    expect(screen.getByRole('alert')).toHaveTextContent(/greater than zero/i);

    await user.clear(screen.getByLabelText(/Amount/i));
    await user.type(screen.getByLabelText(/Amount/i), '250.50');

    // Rapid double click triggers only one POST
    const submitBtn = screen.getByRole('button', { name: /Generate Signed QR/i });
    await user.click(submitBtn);
    await user.click(submitBtn);

    const qrPosts = fetchSpy.mock.calls.filter(([url]) =>
      String(url).endsWith('/api/merchant/qr-requests')
    );
    expect(qrPosts).toHaveLength(1);

    // Backend error preserves form value
    resolvePost(
      jsonResponse(
        {
          success: false,
          error: { code: 'QR_SIGNING_NOT_CONFIGURED', message: 'Key missing' },
        },
        503
      )
    );
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Key missing');
    });
    expect(screen.getByLabelText(/Amount/i)).toHaveValue('250.50');
  });

  it('handles customer camera denial and invalid uploaded image without requesting camera on load', async () => {
    const getUserMediaMock = vi
      .fn()
      .mockRejectedValue(Object.assign(new Error('Denied'), { name: 'NotAllowedError' }));
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: getUserMediaMock },
    });

    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse({
        success: true,
        data: {
          csrf_token: 'csrf-c1',
          user: {
            id: 2,
            full_name: 'Customer One',
            email: 'c@securepay.test',
            role: 'customer',
            email_verified: true,
            is_active: true,
          },
        },
      })
    );

    const user = userEvent.setup();
    renderAppAt('/customer/scan');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Scan & Verify QR/i })).toBeInTheDocument();
    });

    // Camera must not be requested on initial page load
    expect(getUserMediaMock).not.toHaveBeenCalled();

    // Non-image file upload rejected safely
    const fileInput = screen.getByLabelText(/Choose a QR image file/i);
    const badFile = new File(['hello'], 'notes.txt', { type: 'text/plain' });
    fireEvent.change(fileInput, { target: { files: [badFile] } });
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/valid PNG or JPEG image/i);
    });

    // Switch to camera and deny permission
    await user.click(screen.getByRole('button', { name: /Camera Scanner/i }));
    await user.click(screen.getByRole('button', { name: /Start Camera Scanner/i }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/permission was denied/i);
    });
  });

  it('allows admin to filter fraud alerts, mark reviewed, and navigate without extra /api/auth/me calls', async () => {
    const sampleAlerts = [
      {
        id: 10,
        transaction_id: 55,
        alert_type: 'replay_attack',
        severity: 'critical',
        status: 'open',
        description: 'Duplicate consumption attempt detected.',
        created_at: '2026-12-29T12:00:00+00:00',
      },
    ];
    const reviewedAlerts = [{ ...sampleAlerts[0], status: 'reviewed' }];

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-a1',
            user: {
              id: 3,
              full_name: 'Kathi Rakesh',
              email: 'admin@securepay.test',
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
          data: { items: sampleAlerts, total: 1, page: 1, per_page: 15, total_pages: 1 },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { alert: { id: 10, status: 'reviewed' } },
          message: 'Alert #10 marked as reviewed.',
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { items: reviewedAlerts, total: 1, page: 1, per_page: 15, total_pages: 1 },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            stats: {
              users: { total: 3, active: 3, customers: 1, merchants: 1, admins: 1 },
              merchants_count: 1,
              transactions_count: 1,
              open_fraud_alerts_count: 0,
              audit_logs_count: 4,
            },
          },
        })
      );

    const user = userEvent.setup();
    renderAppAt('/admin/fraud-alerts');

    await waitFor(() => {
      expect(screen.getByText('replay_attack')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Mark Reviewed/i }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Confirm Status Update/i }));

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/Alert #10 marked as reviewed/i);
    });

    // Navigate via sidebar to Overview — no extra /api/auth/me request should fire
    await user.click(screen.getByRole('link', { name: /^Overview$/i }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^Kathi Rakesh$/i })).toBeInTheDocument();
    });

    const meCalls = fetchSpy.mock.calls.filter(([url]) =>
      String(url).endsWith('/api/auth/me')
    );
    expect(meCalls).toHaveLength(1);
  });

  it('distinguishes Merchant Verified Transactions from all QR Requests and filters status safely', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-m-tx',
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
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            items: [
              {
                id: 5,
                request_id: 'req-verified-5',
                merchant_code: 'MRC-00001',
                amount: '150.00',
                currency: 'INR',
                status: 'completed',
                key_id: 'sp-ecdsa-p256-v1',
                completed_at: '2026-12-30T16:10:00+00:00',
                expires_at: '2026-12-30T16:15:00+00:00',
              },
            ],
            total: 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        })
      );

    renderAppAt('/merchant/transactions');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Verified Transactions/i })).toBeInTheDocument();
    });
    expect(screen.getByText('Completed (Simulated)')).toBeInTheDocument();
    expect(screen.queryByLabelText(/Filter merchant requests by status/i)).not.toBeInTheDocument();
    const txUrlCall = fetchSpy.mock.calls.find(([url]) =>
      String(url).includes('/api/merchant/requests')
    );
    expect(String(txUrlCall?.[0])).toContain('status=completed');
  });

  it('renders Admin Audit Logs long details safely with expand/collapse and Admin Transactions statuses', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-a-logs',
            user: {
              id: 3,
              full_name: 'Kathi Rakesh',
              email: 'admin@securepay.test',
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
          data: {
            items: [
              {
                id: 99,
                user_id: 2,
                action: 'customer.qr_verified',
                details: {
                  request_id: 'req-long-999999999999999999999999',
                  merchant_code: 'MRC-DEVA-001',
                  amount: '157.00',
                  currency: 'INR',
                  key_id: 'sp-ecdsa-p256-v1',
                  extra_note: '<script>alert(1)</script>',
                },
                created_at: '2026-12-30T16:15:00+00:00',
              },
            ],
            total: 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            items: [
              {
                id: 10,
                request_id: 'req-pending-10',
                merchant_code: 'MRC-DEVA-001',
                amount: '123.00',
                currency: 'INR',
                status: 'pending',
                key_id: 'sp-ecdsa-p256-v1',
                created_at: '2026-12-30T16:16:00+00:00',
              },
            ],
            total: 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        })
      );

    const user = userEvent.setup();
    renderAppAt('/admin/audit-logs');

    await waitFor(() => {
      expect(screen.getByText('customer.qr_verified')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /View Details/i }));
    expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Hide Details/i }));

    await user.click(screen.getByRole('link', { name: /^Transactions$/i }));
    await waitFor(() => {
      expect(screen.getByText('req-pending-10')).toBeInTheDocument();
      expect(screen.getAllByText('Pending (Unverified)').length).toBeGreaterThanOrEqual(2);
    });
  });

  it('allows merchant to update business name safely, prevents duplicate submit, and reflects update in Generate QR', async () => {
    let currentBusinessName = 'Original Campus Store';
    let patchCalls = 0;
    let resolvePatch;
    const patchPromise = new Promise((resolve) => {
      resolvePatch = resolve;
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      const method = String(options.method || 'GET').toUpperCase();

      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-merchant-profile',
            user: {
              id: 1,
              full_name: 'Merchant User',
              email: 'merchant@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
              merchant: {
                id: 10,
                merchant_name: currentBusinessName,
                merchant_code: 'MRC-DEVA-001',
                signing_key_mode: 'ecdsa_p256',
              },
            },
          },
        });
      }

      if (target.endsWith('/api/merchant/profile') && method === 'PATCH') {
        patchCalls += 1;
        expect(options.headers?.['X-CSRF-Token']).toBe('csrf-merchant-profile');
        const body = JSON.parse(String(options.body || '{}'));
        expect(body).toEqual({ merchant_name: 'Campus Fresh Cafe' });
        await patchPromise;
        currentBusinessName = body.merchant_name;
        return jsonResponse({
          success: true,
          data: {
            merchant: {
              id: 10,
              merchant_name: currentBusinessName,
              merchant_code: 'MRC-DEVA-001',
              signing_key_mode: 'ecdsa_p256',
            },
            previous_merchant_name: 'Original Campus Store',
            changed: true,
          },
          message: 'Business name updated successfully.',
        });
      }

      if (target.endsWith('/api/merchant/dashboard')) {
        return jsonResponse({
          success: true,
          data: {
            merchant: {
              id: 10,
              merchant_name: currentBusinessName,
              merchant_code: 'MRC-DEVA-001',
              signing_key_mode: 'ecdsa_p256',
            },
            supported_currencies: ['INR'],
            qr_readiness: {
              signing_available: true,
              reason: '',
            },
            recent_requests: [],
          },
        });
      }

      throw new Error(`Unexpected fetch: ${method} ${target}`);
    });

    const user = userEvent.setup();
    renderAppAt('/merchant/profile');

    const nameInput = await screen.findByLabelText(/Business Name \(Editable\)/i);
    const codeInput = screen.getByLabelText(/Merchant Code \(Immutable\)/i);
    expect(codeInput).toHaveAttribute('readonly');
    expect(codeInput).toHaveValue('MRC-DEVA-001');
    expect(nameInput).toHaveValue('Original Campus Store');

    // Client-side validation rejects angle brackets without dispatching PATCH
    await user.clear(nameInput);
    await user.type(nameInput, '<script>alert(1)</script>');
    await user.click(screen.getByRole('button', { name: /Save Business Name/i }));
    expect(screen.getByText(/Business name contains unsupported characters\./i)).toBeInTheDocument();
    expect(patchCalls).toBe(0);

    // Valid name submits once even if clicked twice while in-flight
    await user.clear(nameInput);
    await user.type(nameInput, 'Campus Fresh Cafe');
    const saveButton = screen.getByRole('button', { name: /Save Business Name/i });
    await user.click(saveButton);
    await user.click(saveButton);
    expect(patchCalls).toBe(1);

    resolvePatch();

    await waitFor(() => {
      expect(
        screen.getByText(/Business name updated to "Campus Fresh Cafe"\./i)
      ).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/Business Name \(Editable\)/i)).toHaveValue(
      'Campus Fresh Cafe'
    );

    // Navigate to Generate QR and confirm updated authenticated business name appears read-only
    await user.click(screen.getByRole('link', { name: /Generate QR/i }));
    await waitFor(() => {
      expect(screen.getByDisplayValue('Campus Fresh Cafe')).toBeInTheDocument();
    });
    const qrNameInput = screen.getByDisplayValue('Campus Fresh Cafe');
    const qrCodeInput = screen.getByDisplayValue('MRC-DEVA-001');
    expect(qrNameInput).toHaveAttribute('readonly');
    expect(qrCodeInput).toHaveAttribute('readonly');
  });
});

