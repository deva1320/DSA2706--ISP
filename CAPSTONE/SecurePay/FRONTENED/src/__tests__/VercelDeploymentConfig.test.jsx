import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import fs from 'node:fs';
import path from 'node:path';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import {
  apiRequest,
  buildApiUrl,
  clearCsrfToken,
  resetConnectionStatus,
  resolveApiBaseUrl,
} from '../services/api';
import { getGoogleLoginUrl } from '../services/authService';
import {
  buildSecurePayDeepLink,
  getConfiguredPublicAppOrigin,
  isLocalhostOrigin,
  parseSecurePayQrInput,
} from '../utils/qrParser';

const SAMPLE_SIGNED_TOKEN = JSON.stringify({
  p: {
    ver: 1,
    rid: 'req_vercel_001',
    mid: 'MRC-DEVA-001',
    amt: 15000,
    cur: 'INR',
    iat: 1767000000,
    exp: 1767000300,
    non: 'nonce_vercel_001',
    kid: 'sp-ecdsa-p256-v1',
  },
  s: 'MEUCIQDXyZ_sample-ECDSA-signature_0123456789',
});

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderAppRoute(initialRoute) {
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

describe('Task 2 Vercel Deployment, Same-Origin API & SPA Routing', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('defines valid Vercel rewrites with /api proxy precedence over SPA fallback and documented placeholder', () => {
    const vercelPath = path.resolve(process.cwd(), 'vercel.json');
    const raw = fs.readFileSync(vercelPath, 'utf-8');
    const parsed = JSON.parse(raw);

    expect(Array.isArray(parsed.rewrites)).toBe(true);
    expect(parsed.rewrites.length).toBeGreaterThanOrEqual(2);
    expect(parsed.redirects).toBeUndefined();

    const apiIndex = parsed.rewrites.findIndex((rule) =>
      String(rule.source).startsWith('/api')
    );
    const spaIndex = parsed.rewrites.findIndex(
      (rule) => rule.destination === '/index.html'
    );

    expect(apiIndex).toBe(0);
    expect(spaIndex).toBeGreaterThan(apiIndex);
    expect(parsed.rewrites[apiIndex].source).toBe('/api/:path*');
    expect(parsed.rewrites[apiIndex].destination).toContain('REPLACE_WITH_RENDER_BACKEND_HOSTNAME');
    expect(parsed.rewrites[apiIndex].destination).toContain('/api/:path*');
    expect(parsed.rewrites[apiIndex].destination).not.toMatch(/localhost|127\.0\.0\.1/i);
    expect(parsed.rewrites[spaIndex].source).toBe('/(.*)');
    expect(parsed.rewrites[spaIndex].destination).toBe('/index.html');
  });

  it('resolves same-origin production API URLs without localhost leaks or duplicate /api prefixes', () => {
    expect(resolveApiBaseUrl('', { isProd: true })).toBe('');
    expect(resolveApiBaseUrl('/', { isProd: true })).toBe('');
    expect(resolveApiBaseUrl('http://localhost:5000', { isProd: true })).toBe('');
    expect(resolveApiBaseUrl('http://127.0.0.1:5000/', { isProd: true })).toBe('');
    expect(
      resolveApiBaseUrl('https://securepay-frontend.vercel.app/', { isProd: true })
    ).toBe('https://securepay-frontend.vercel.app');
    expect(
      resolveApiBaseUrl('https://securepay-frontend.vercel.app/api/', { isProd: true })
    ).toBe('https://securepay-frontend.vercel.app');
    expect(resolveApiBaseUrl('/api', { isProd: true })).toBe('');

    expect(buildApiUrl('/api/auth/me', '')).toBe('/api/auth/me');
    expect(buildApiUrl('api/auth/google/login', '')).toBe('/api/auth/google/login');
    expect(
      buildApiUrl('/api/health', 'https://securepay-frontend.vercel.app/api')
    ).toBe('https://securepay-frontend.vercel.app/api/health');

    // Existing test/dev default continues to resolve cleanly.
    expect(getGoogleLoginUrl()).toMatch(/\/api\/auth\/google\/login$/);
  });

  it('preserves credentials include and X-CSRF-Token headers on same-origin API mutations', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({ success: true, data: { csrf_token: 'csrf-vercel-123' } })
      )
      .mockResolvedValueOnce(
        jsonResponse({ success: true, data: { status: 'awaiting_confirmation' } })
      );

    // Override module base via explicit relative path call behavior check
    await apiRequest('/api/customer/verify-qr', {
      method: 'POST',
      body: { qr_data: SAMPLE_SIGNED_TOKEN },
    });

    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(fetchSpy.mock.calls[0][0]).toMatch(/\/api\/auth\/csrf$/);
    expect(fetchSpy.mock.calls[0][0]).not.toContain('/api/api');
    expect(fetchSpy.mock.calls[0][1]).toMatchObject({ credentials: 'include' });

    expect(fetchSpy.mock.calls[1][0]).toMatch(/\/api\/customer\/verify-qr$/);
    expect(fetchSpy.mock.calls[1][0]).not.toContain('/api/api');
    expect(fetchSpy.mock.calls[1][1]).toMatchObject({
      method: 'POST',
      credentials: 'include',
    });
    expect(fetchSpy.mock.calls[1][1].headers['X-CSRF-Token']).toBe('csrf-vercel-123');
  });

  it('uses canonical VITE_PUBLIC_APP_URL for generated QR deep links and validates external phone scans', () => {
    vi.stubEnv('VITE_PUBLIC_APP_URL', 'https://securepay-prod.vercel.app/');

    const origin = getConfiguredPublicAppOrigin();
    expect(origin).toBe('https://securepay-prod.vercel.app');
    expect(isLocalhostOrigin(origin)).toBe(false);

    const deepLink = buildSecurePayDeepLink(SAMPLE_SIGNED_TOKEN);
    expect(
      deepLink.startsWith('https://securepay-prod.vercel.app/customer/scan?v=1&qr=')
    ).toBe(true);

    const parsed = parseSecurePayQrInput(deepLink);
    expect(parsed.ok).toBe(true);
    expect(parsed.format).toBe('deep_link');
    expect(parsed.rawQrData).toBe(SAMPLE_SIGNED_TOKEN);
  });

  it('routes all required SPA routes cleanly without 404 or redirect loops', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((url) => {
      if (String(url).endsWith('/api/auth/me')) {
        return Promise.resolve(
          jsonResponse(
            {
              success: false,
              error: { code: 'UNAUTHENTICATED', message: 'Not logged in' },
            },
            401
          )
        );
      }
      return Promise.resolve(jsonResponse({ success: true, data: {} }));
    });

    const homeRender = renderAppRoute('/');
    await waitFor(() => {
      expect(screen.getByText(/Secure QR Payments/i)).toBeInTheDocument();
    });
    homeRender.unmount();

    const loginRender = renderAppRoute('/login');
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Continue with Google/i })).toBeInTheDocument();
    });
    loginRender.unmount();

    const protectedPaths = [
      `/customer/scan?v=1&qr=${encodeURIComponent(SAMPLE_SIGNED_TOKEN)}`,
      '/customer/history',
      '/merchant/generate-qr',
      '/admin',
      '/auth/callback',
    ];

    for (const route of protectedPaths) {
      const rendered = renderAppRoute(route);
      await waitFor(() => {
        expect(
          screen.getByRole('button', { name: /Continue with Google/i })
        ).toBeInTheDocument();
      });
      rendered.unmount();
    }
  });
});

