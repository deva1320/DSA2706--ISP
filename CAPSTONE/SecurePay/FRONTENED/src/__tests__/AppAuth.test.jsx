import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { Login } from '../pages/Login';
import { clearCsrfToken, resetConnectionStatus } from '../services/api';

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderAppAt(initialRoute = '/') {
  clearCsrfToken();
  resetConnectionStatus();
  return render(
    <MemoryRouter initialEntries={[initialRoute]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe('SecurePay Google-Only Authentication & Routing', () => {
  it('redirects unauthenticated protected route to /login after session check', async () => {
    let resolveMe;
    const pendingMe = new Promise((resolve) => {
      resolveMe = resolve;
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(() => pendingMe);

    renderAppAt('/merchant');
    expect(screen.getByText(/Verifying SecurePay session/i)).toBeInTheDocument();

    resolveMe(
      jsonResponse(
        {
          success: false,
          error: { code: 'UNAUTHENTICATED', message: 'Authentication is required.' },
        },
        401
      )
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Continue with Google/i })).toBeInTheDocument();
    });
  });

  it('renders Google-only login immediately without waiting on /api/auth/me and prevents duplicate clicks', async () => {
    // Keep /api/auth/me pending to prove clicking Sign in with Google does not wait for it.
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => new Promise(() => {}));
    const redirectSpy = vi.fn();
    const user = userEvent.setup();

    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider>
          <Login onRedirect={redirectSpy} />
        </AuthProvider>
      </MemoryRouter>
    );

    const googleButton = screen.getByRole('button', { name: /Continue with Google/i });
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();

    await user.click(googleButton);
    await user.click(googleButton);

    expect(redirectSpy).toHaveBeenCalledTimes(1);
    expect(redirectSpy).toHaveBeenCalledWith('http://localhost:5000/api/auth/google/login');
    expect(screen.getByText(/Redirecting to Google/i)).toBeInTheDocument();
    expect(screen.getByTestId('auth-status-indicator')).toHaveTextContent(
      /Redirecting to SecurePay/i
    );
    expect(screen.getByTestId('auth-status-spinner')).toBeInTheDocument();
    expect(screen.queryByTestId('auth-status-checkmark')).not.toBeInTheDocument();
  });

  it('displays clear approval message when Google account is not provisioned', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse({ success: false, error: { code: 'UNAUTHENTICATED', message: 'No session' } }, 401)
    );

    renderAppAt('/login?error=account_not_provisioned');

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(
        /has not yet been approved for SecurePay access/i
      );
    });
  });

  it('completes /auth/callback with a single deduplicated /api/auth/me call and routes by role', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-456',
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
            stats: { verified_payments_count: 0, login_count: 1 },
            recent_payments: [],
            qr_verification_enabled: false,
          },
        })
      );

    renderAppAt('/auth/callback');

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /Welcome, Kamasani Lokesh Reddy/i })).toBeInTheDocument();
      },
      { timeout: 4000 }
    );
    const meCalls = fetchSpy.mock.calls.filter(([url]) =>
      String(url).endsWith('/api/auth/me')
    );
    expect(meCalls).toHaveLength(1);
  });

  it('routes authenticated admin to /admin and blocks non-admin roles', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-admin-1',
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
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            stats: {
              users: { total: 3, active: 3, customers: 1, merchants: 1, admins: 1 },
              merchants_count: 1,
              transactions_count: 0,
              open_fraud_alerts_count: 0,
              audit_logs_count: 2,
            },
          },
        })
      );

    renderAppAt('/customer');

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /Admin Overview/i })).toBeInTheDocument();
      },
      { timeout: 4000 }
    );
  });

  it('redirects authenticated merchant away from /admin and supports CSRF-protected logout', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-merchant-1',
            user: {
              id: 1,
              full_name: 'Voluvoju Deva Chary',
              email: 'deva@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
              merchant: { merchant_code: 'MRC-DEVA-001' },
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
              full_name: 'Voluvoju Deva Chary',
              email: 'deva@securepay.test',
              role: 'merchant',
              is_active: true,
            },
            merchant: { merchant_name: 'Deva Store', merchant_code: 'MRC-DEVA-001' },
            stats: { total_qr_requests: 0, verified_transactions: 0 },
            recent_requests: [],
            qr_generation_enabled: false,
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({ success: true, message: 'Logged out successfully.' })
      );

    const user = userEvent.setup();
    renderAppAt('/admin');

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /Merchant Overview/i })).toBeInTheDocument();
      },
      { timeout: 4000 }
    );
    expect(screen.getByText('MRC-DEVA-001')).toBeInTheDocument();

    const signOutButtons = screen.getAllByRole('button', { name: /Sign out/i });
    await user.click(signOutButtons[0]);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Continue with Google/i })).toBeInTheDocument();
    });

    const logoutCall = fetchSpy.mock.calls.find(([url]) =>
      String(url).endsWith('/api/auth/logout')
    );
    expect(logoutCall).toBeTruthy();
    expect(logoutCall[1].method).toBe('POST');
    expect(logoutCall[1].headers['X-CSRF-Token']).toBe('csrf-merchant-1');
  });

  it('displays safe database connectivity error when redirected with database_unavailable', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse(
        { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
        401
      )
    );

    renderAppAt('/login?error=database_unavailable');

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(
        /Unable to reach the authentication database/i
      );
    });
  });

  it('shows green checkmark only after backend confirms authentication and handles session/timeout failures cleanly', async () => {
    let resolveMe;
    const pendingMe = new Promise((resolve) => {
      resolveMe = resolve;
    });

    vi.spyOn(globalThis, 'fetch')
      .mockImplementationOnce(() => pendingMe)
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
            stats: { verified_payments_count: 0, login_count: 1 },
            recent_payments: [],
            qr_verification_enabled: false,
          },
        })
      );

    renderAppAt('/auth/callback');

    expect(screen.getByTestId('auth-status-indicator')).toHaveTextContent(
      /Redirecting to SecurePay/i
    );
    expect(screen.getByTestId('auth-status-spinner')).toBeInTheDocument();
    expect(screen.queryByTestId('auth-status-checkmark')).not.toBeInTheDocument();

    resolveMe(
      jsonResponse({
        success: true,
        data: {
          csrf_token: 'csrf-ok',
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
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Welcome, Kamasani Lokesh Reddy/i })).toBeInTheDocument();
    });
    expect(screen.getByTestId('auth-status-checkmark')).toBeInTheDocument();
  });

  it('never shows success checkmark when /api/auth/me rejects callback session with 401', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
          401
        )
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
          401
        )
      );

    renderAppAt('/auth/callback');

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(
        /session could not be established/i
      );
    });
    expect(screen.queryByTestId('auth-status-checkmark')).not.toBeInTheDocument();
  });

  it('shows network timeout error message when /api/auth/me times out during callback', async () => {
    const abortErr = new Error('The operation was aborted.');
    abortErr.name = 'AbortError';
    vi.spyOn(globalThis, 'fetch')
      .mockRejectedValueOnce(abortErr)
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
          401
        )
      );

    renderAppAt('/auth/callback');

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(
        /timed out while verifying your session/i
      );
    });
    expect(screen.queryByTestId('auth-status-checkmark')).not.toBeInTheDocument();
  });

  it('allows checking database connection from login error banner and confirms recovery', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
          401
        )
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            success: false,
            error: {
              code: 'DATABASE_UNAVAILABLE',
              message: 'Database health check failed.',
              details: {
                database: 'disconnected',
                reason: 'dns_resolution_failed',
                diagnostic_message:
                  'The operating system DNS resolver could not resolve the database hostname.',
              },
            },
          },
          503
        )
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { status: 'healthy', database: 'connected' },
        })
      );

    const user = userEvent.setup();
    renderAppAt('/login?error=database_unavailable');

    const checkBtn = await screen.findByRole('button', {
      name: /Check Database Connection/i,
    });
    await user.click(checkBtn);

    await waitFor(() => {
      expect(screen.getByText(/operating system DNS resolver/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Check Database Connection/i }));
    await waitFor(() => {
      expect(screen.getByText(/Database connection restored/i)).toBeInTheDocument();
    });
  });

  it('shows retryable unavailable screen when /api/auth/me returns 503 and recovers into dashboard', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse(
          {
            success: false,
            error: {
              code: 'DATABASE_UNAVAILABLE',
              message: 'Database temporarily unavailable.',
              details: {
                reason: 'connection_timeout',
                diagnostic_message: 'Connection to PostgreSQL timed out.',
              },
            },
          },
          503
        )
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-admin-retry',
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
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            stats: {
              users: { total: 3, active: 3, customers: 1, merchants: 1, admins: 1 },
              merchants_count: 1,
              transactions_count: 0,
              open_fraud_alerts_count: 0,
              audit_logs_count: 2,
            },
          },
        })
      );

    const user = userEvent.setup();
    renderAppAt('/admin');

    await waitFor(() => {
      expect(screen.getByText(/Database Connection Unavailable/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Connection to PostgreSQL timed out/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Retry Connection/i }));

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Admin Overview/i })).toBeInTheDocument();
    });
  });

  it('shows connection check button on /login when /api/auth/me times out and recovers cleanly', async () => {
    const abortErr = new Error('The operation was aborted.');
    abortErr.name = 'AbortError';

    vi.spyOn(globalThis, 'fetch')
      .mockRejectedValueOnce(abortErr)
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: { status: 'healthy', database: 'connected' },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
          401
        )
      );

    const user = userEvent.setup();
    renderAppAt('/login');

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/took too long to respond/i);
    });

    const checkBtn = screen.getByRole('button', { name: /Check Database Connection/i });
    await user.click(checkBtn);

    await waitFor(() => {
      expect(screen.getByText(/Database connection restored/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('retries failed dashboard read once with bounded backoff and preserves data + shows connection status pill', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-admin-read-retry',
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
      .mockResolvedValueOnce(
        jsonResponse(
          {
            success: false,
            error: {
              code: 'DATABASE_UNAVAILABLE',
              message: 'Database health check failed.',
              details: {
                reason: 'database_unavailable',
                diagnostic_message: 'PostgreSQL temporarily unavailable.',
              },
            },
          },
          503
        )
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            stats: {
              users: { total: 4, active: 4, customers: 2, merchants: 1, admins: 1 },
              merchants_count: 1,
              transactions_count: 2,
              open_fraud_alerts_count: 0,
              audit_logs_count: 5,
            },
          },
        })
      );

    renderAppAt('/admin');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Admin Overview/i })).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText('4')).toBeInTheDocument();
    });
    expect(screen.getByTestId('connection-status-pill')).toHaveTextContent(/Connected/i);
  });

  it('renders public Home page with security overview and navigates to redesigned Login screen', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse(
        { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
        401
      )
    );

    const user = userEvent.setup();
    renderAppAt('/');

    expect(
      screen.getByRole('heading', { name: /Secure QR Payments\./i })
    ).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Overview' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Security' })).toBeInTheDocument();
    expect(
      screen.getByPlaceholderText('Explore SecurePay security features')
    ).toBeInTheDocument();
    expect(screen.getByText(/How SecurePay Works/i)).toBeInTheDocument();
    expect(
      screen.getAllByText(/Replay Attack Protection/i).length
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Frequently Asked Questions/i)).toBeInTheDocument();
    expect(
      screen.getAllByText(/no real bank or UPI transfers occur/i).length
    ).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole('tab', { name: 'Security' }));
    expect(screen.getByRole('tab', { name: 'Security' })).toHaveAttribute(
      'aria-selected',
      'true'
    );

    await user.click(screen.getByRole('link', { name: /Get Started/i }));

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: /Welcome to SecurePay/i })
      ).toBeInTheDocument();
    });
    expect(screen.getByText(/Sign in securely to continue\./i)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Continue with Google/i })
    ).toBeInTheDocument();
    expect(screen.queryByTestId('auth-status-indicator')).not.toBeInTheDocument();
  });

  it('hides OAuth redirect toast on normal loads and clears stale redirecting UI on pageshow or cancellation', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse(
        { success: false, error: { code: 'UNAUTHENTICATED', message: 'Required.' } },
        401
      )
    );
    const redirectSpy = vi.fn();
    const user = userEvent.setup();

    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider>
          <Login onRedirect={redirectSpy} />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(screen.queryByTestId('auth-status-indicator')).not.toBeInTheDocument();

    const btn = screen.getByRole('button', { name: /Continue with Google/i });
    await user.click(btn);
    expect(screen.getByTestId('auth-status-indicator')).toBeInTheDocument();
    expect(screen.getByTestId('auth-status-spinner')).toBeInTheDocument();
    expect(btn).toBeDisabled();

    // Simulate browser back / bfcache restore clearing stale redirecting UI
    window.dispatchEvent(new Event('pageshow'));

    await waitFor(() => {
      expect(screen.queryByTestId('auth-status-indicator')).not.toBeInTheDocument();
    });
    expect(
      screen.getByRole('button', { name: /Continue with Google/i })
    ).toBeEnabled();
  });
});
