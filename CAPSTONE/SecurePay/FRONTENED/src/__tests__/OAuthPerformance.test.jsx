import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { Login } from '../pages/Login';
import {
  apiRequest,
  clearCsrfToken,
  resetConnectionStatus,
} from '../services/api';
import { getGoogleLoginUrl } from '../services/authService';
import {
  clearLoginPerfTrace,
  getLoginPerfSnapshot,
} from '../utils/loginPerf';

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('OAuth Login Performance, Correlation & Prefetch Optimizations', () => {
  it('propagates correlation IDs cleanly from click through callback to dashboard without duplicate calls', async () => {
    clearCsrfToken();
    resetConnectionStatus();
    clearLoginPerfTrace();

    const assignSpy = vi.fn();
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse({ success: false, error: { code: 'UNAUTHENTICATED' } }, 401)
    );

    const originalLocation = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, assign: assignSpy, pathname: '/login' },
    });

    try {
      const user = userEvent.setup();
      render(
        <MemoryRouter initialEntries={['/login']}>
          <AuthProvider>
            <Login />
          </AuthProvider>
        </MemoryRouter>
      );

      const btn = screen.getByRole('button', { name: /Continue with Google/i });
      await user.click(btn);

      expect(assignSpy).toHaveBeenCalledTimes(1);
      const launchedUrl = assignSpy.mock.calls[0][0];
      expect(launchedUrl).toMatch(/\/api\/auth\/google\/login\?cid=sp_[a-f0-9]{12}$/);

      const traceAfterClick = getLoginPerfSnapshot();
      expect(traceAfterClick?.cid).toMatch(/^sp_[a-f0-9]{12}$/);
      expect(typeof traceAfterClick?.clickPerfMs).toBe('number');
    } finally {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: originalLocation,
      });
    }

    // Complete callback and verify /api/auth/me + prefetched dashboard issue only 1 call each
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-perf-1',
            timing: { cid: getLoginPerfSnapshot().cid, total_ms: 12.4 },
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
            stats: { verified_payments_count: 1, login_count: 2 },
            recent_payments: [],
            qr_verification_enabled: true,
          },
        })
      );

    render(
      <MemoryRouter initialEntries={['/auth/callback']}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(
      () => {
        expect(
          screen.getByRole('heading', { name: /Welcome, Kamasani Lokesh Reddy/i })
        ).toBeInTheDocument();
      },
      { timeout: 4000 }
    );

    const meCalls = fetchSpy.mock.calls.filter(([u]) => String(u).endsWith('/api/auth/me'));
    const dashCalls = fetchSpy.mock.calls.filter(([u]) =>
      String(u).endsWith('/api/customer/dashboard')
    );
    expect(meCalls).toHaveLength(1);
    expect(dashCalls).toHaveLength(1);

    const finalPerf = getLoginPerfSnapshot();
    expect(finalPerf?.role).toBe('customer');
    expect(typeof finalPerf?.authMeFrontendMs).toBe('number');
    expect(typeof finalPerf?.dashboardReadyMs).toBe('number');
    expect(finalPerf?.backendTiming?.total_ms).toBe(12.4);
  });

  it('deduplicates concurrent GET requests even when callers supply independent AbortSignals', async () => {
    clearCsrfToken();
    let resolveFetch;
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveFetch = resolve;
        })
    );

    const controllerA = new AbortController();
    const controllerB = new AbortController();

    const pPrefetch = apiRequest('/api/merchant/dashboard');
    const pComponentA = apiRequest('/api/merchant/dashboard', { signal: controllerA.signal });
    const pComponentB = apiRequest('/api/merchant/dashboard', { signal: controllerB.signal });

    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // Aborting caller A must not cancel caller B or prefetch
    controllerA.abort();
    await expect(pComponentA).rejects.toMatchObject({ code: 'REQUEST_ABORTED' });

    resolveFetch(jsonResponse({ success: true, data: { stats: { total_qr_requests: 4 } } }));

    const [resPrefetch, resB] = await Promise.all([pPrefetch, pComponentB]);
    expect(resPrefetch.data.stats.total_qr_requests).toBe(4);
    expect(resB.data.stats.total_qr_requests).toBe(4);
    expect(getGoogleLoginUrl('sp_abc123')).toMatch(/\?cid=sp_abc123$/);
  });
});

