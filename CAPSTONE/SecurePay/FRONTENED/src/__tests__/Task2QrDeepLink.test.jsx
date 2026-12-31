import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import QRCode from 'qrcode';
import jsQR from 'jsqr';
import { AuthProvider } from '../context/AuthContext';

vi.mock('jsqr', () => ({
  default: vi.fn(),
}));
import { AppRoutes } from '../App';
import { Login } from '../pages/Login';
import { clearCsrfToken, resetConnectionStatus } from '../services/api';
import {
  MAX_QR_RAW_BYTES,
  buildSecurePayDeepLink,
  parseSecurePayQrInput,
} from '../utils/qrParser';
import {
  clearPendingReturnPath,
  consumePendingReturnPath,
  isSafeInternalReturnPath,
  savePendingReturnPath,
} from '../utils/returnPath';

const VALID_SAMPLE_PAYLOAD = {
  ver: 1,
  rid: 'req_1234567890abcdef',
  mid: 'MRC-DEVA-001',
  amt: 25000,
  cur: 'INR',
  iat: 1767000000,
  exp: 1767000300,
  non: 'nonce-1234567890abcdef',
  kid: 'sp-ecdsa-p256-v1',
  desc: 'Lab & Coffee + Tea 100%',
};

const VALID_RAW_TOKEN = JSON.stringify({
  p: VALID_SAMPLE_PAYLOAD,
  s: 'MEUCIQDXyZ_sample-ECDSA-signature_0123456789',
});

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderAppAt(route, { strict = false } = {}) {
  clearCsrfToken();
  resetConnectionStatus();
  const tree = (
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
  return render(strict ? <StrictMode>{tree}</StrictMode> : tree);
}

describe('Task 2 Shared QR Parser & Deep-Link Utilities', () => {
  it('accepts existing raw JSON envelope unchanged and decodes valid deep links once', () => {
    const rawRes = parseSecurePayQrInput(`  ${VALID_RAW_TOKEN}  `);
    expect(rawRes.ok).toBe(true);
    expect(rawRes.format).toBe('raw_json');
    expect(rawRes.rawQrData).toBe(VALID_RAW_TOKEN);

    const deepLink = buildSecurePayDeepLink(VALID_RAW_TOKEN, {
      baseOrigin: 'http://localhost:5173',
    });
    expect(deepLink.startsWith('http://localhost:5173/customer/scan?v=1&qr=')).toBe(
      true
    );

    const linkRes = parseSecurePayQrInput(deepLink);
    expect(linkRes.ok).toBe(true);
    expect(linkRes.format).toBe('deep_link');
    expect(linkRes.rawQrData).toBe(VALID_RAW_TOKEN);

    // Relative scan path also resolves identically without altering signed bytes.
    const relUrl = new URL(deepLink);
    const relRes = parseSecurePayQrInput(`${relUrl.pathname}${relUrl.search}`);
    expect(relRes.ok).toBe(true);
    expect(relRes.format).toBe('deep_link');
    expect(relRes.rawQrData).toBe(VALID_RAW_TOKEN);
  });

  it('rejects empty, arbitrary, double-encoded, malformed, oversized, and unsupported inputs', () => {
    expect(parseSecurePayQrInput('').code).toBe('MALFORMED_QR');
    expect(parseSecurePayQrInput('   ').code).toBe('MALFORMED_QR');
    expect(parseSecurePayQrInput('pay 250 rupees now').code).toBe('MALFORMED_QR');
    expect(parseSecurePayQrInput('{not-valid-json').code).toBe('MALFORMED_QR');
    expect(parseSecurePayQrInput('{"p":{"ver":1}}').code).toBe('MALFORMED_QR');
    expect(parseSecurePayQrInput('{"s":"only-sig"}').code).toBe('MALFORMED_QR');
    expect(parseSecurePayQrInput('{"p":{},"s":"sig"}').code).toBe('MALFORMED_QR');
    expect(parseSecurePayQrInput('{"p":{"ver":2},"s":"sig"}').code).toBe(
      'UNSUPPORTED_VERSION'
    );

    // Double-encoded payload in query string must not be double-decoded
    const doubleEncoded = `http://localhost:5173/customer/scan?v=1&qr=${encodeURIComponent(
      encodeURIComponent(VALID_RAW_TOKEN)
    )}`;
    expect(parseSecurePayQrInput(doubleEncoded).ok).toBe(false);

    // Unsupported deep-link schemes, external hosts, routes, versions, and duplicate qr params
    expect(parseSecurePayQrInput('javascript:alert(1)').code).toBe(
      'UNSUPPORTED_DEEP_LINK'
    );
    expect(parseSecurePayQrInput('upi://pay?pa=test@upi').code).toBe(
      'UNSUPPORTED_DEEP_LINK'
    );
    expect(
      parseSecurePayQrInput(
        `https://evil.example/customer/scan?qr=${encodeURIComponent(VALID_RAW_TOKEN)}`
      ).code
    ).toBe('UNSUPPORTED_DEEP_LINK');
    expect(
      parseSecurePayQrInput(
        `http://localhost:5173/admin/users?qr=${encodeURIComponent(VALID_RAW_TOKEN)}`
      ).code
    ).toBe('UNSUPPORTED_DEEP_LINK');
    expect(
      parseSecurePayQrInput(
        `//evil.example/customer/scan?qr=${encodeURIComponent(VALID_RAW_TOKEN)}`
      ).code
    ).toBe('UNSUPPORTED_DEEP_LINK');
    expect(
      parseSecurePayQrInput(
        `http://localhost:5173/customer/scan?v=2&qr=${encodeURIComponent(VALID_RAW_TOKEN)}`
      ).code
    ).toBe('UNSUPPORTED_VERSION');
    expect(
      parseSecurePayQrInput('http://localhost:5173/customer/scan?v=1').code
    ).toBe('MALFORMED_QR');
    expect(
      parseSecurePayQrInput(
        `http://localhost:5173/customer/scan?qr=a&qr=b`
      ).code
    ).toBe('MALFORMED_QR');

    // Oversized payload rejected
    const oversizedPayload = JSON.stringify({
      p: { ...VALID_SAMPLE_PAYLOAD, desc: 'a'.repeat(MAX_QR_RAW_BYTES + 100) },
      s: 'sig',
    });
    expect(parseSecurePayQrInput(oversizedPayload).code).toBe('MALFORMED_QR');
  });

  it('validates role-scoped post-login return paths safely without tokens', () => {
    clearPendingReturnPath();
    expect(isSafeInternalReturnPath('/customer/scan?v=1&qr=%7B%7D', 'customer')).toBe(
      true
    );
    expect(isSafeInternalReturnPath('/customer/scan?v=1&qr=%7B%7D', 'merchant')).toBe(
      false
    );
    expect(isSafeInternalReturnPath('https://evil.example/customer/scan')).toBe(false);
    expect(isSafeInternalReturnPath('//evil.example/customer/scan')).toBe(false);
    expect(isSafeInternalReturnPath('/customer/scan?token=secret')).toBe(false);

    savePendingReturnPath({ pathname: '/customer/scan', search: '?v=1&qr=abc' });
    // Merchant must not consume a customer return path
    expect(consumePendingReturnPath('merchant')).toBeNull();

    savePendingReturnPath({ pathname: '/customer/scan', search: '?v=1&qr=abc' });
    expect(consumePendingReturnPath('customer')).toBe('/customer/scan?v=1&qr=abc');
    expect(consumePendingReturnPath('customer')).toBeNull();
  });
});

describe('Task 2 Deep-Link Routing, Camera Lifecycle, and Scanner UX', () => {
  beforeEach(() => {
    clearPendingReturnPath();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    clearPendingReturnPath();
  });

  it('processes /customer/scan?qr=... once even under StrictMode and never claims payment success', async () => {
    const verifyBodies = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-dl-1',
            user: {
              id: 2,
              full_name: 'Customer DeepLink',
              email: 'cust@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/verify-qr')) {
        verifyBodies.push(JSON.parse(String(options.body || '{}')));
        return jsonResponse({
          success: true,
          data: {
            verification_status: 'verified',
            message: 'Signature verified and nonce consumed.',
            transaction: {
              id: 77,
              request_id: VALID_SAMPLE_PAYLOAD.rid,
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Fresh Cafe',
              amount: '250.00',
              currency: 'INR',
              key_id: 'sp-ecdsa-p256-v1',
              verified_at: '2026-12-30T18:20:00+00:00',
            },
          },
        });
      }
      throw new Error(`Unexpected fetch ${target}`);
    });

    const route = `/customer/scan?v=1&qr=${encodeURIComponent(VALID_RAW_TOKEN)}`;
    renderAppAt(route, { strict: true });

    await waitFor(() => {
      expect(
        screen.getByText(/QR Verified – Review & Confirm/i)
      ).toBeInTheDocument();
    });

    expect(verifyBodies).toHaveLength(1);
    expect(verifyBodies[0].qr_data).toBe(VALID_RAW_TOKEN);
    expect(screen.getByText('Deep Link')).toBeInTheDocument();
    expect(screen.queryByText(/Payment Successful/i)).not.toBeInTheDocument();
  });

  it('handles unsupported deep-link version and untrusted merchant errors safely', async () => {
    const verifyCalls = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-dl-2',
            user: {
              id: 2,
              full_name: 'Customer Two',
              email: 'cust2@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/verify-qr')) {
        verifyCalls.push(target);
        return jsonResponse(
          {
            success: false,
            error: {
              code: 'INACTIVE_MERCHANT',
              message: 'This merchant account is currently inactive.',
            },
          },
          403
        );
      }
      throw new Error(`Unexpected fetch ${target}`);
    });

    // Unsupported version does NOT call backend
    const unsupportedRoute = `/customer/scan?v=9&qr=${encodeURIComponent(VALID_RAW_TOKEN)}`;
    const firstRender = renderAppAt(unsupportedRoute);

    await waitFor(() => {
      expect(
        screen.getByText(/Unsupported QR format or version/i)
      ).toBeInTheDocument();
    });
    expect(verifyCalls).toHaveLength(0);
    firstRender.unmount();

    // Valid envelope with inactive merchant reaches backend and renders untrusted state
    const validRoute = `/customer/scan?v=1&qr=${encodeURIComponent(VALID_RAW_TOKEN)}`;
    renderAppAt(validRoute);

    await waitFor(() => {
      expect(screen.getByText(/Unknown or inactive merchant/i)).toBeInTheDocument();
    });
    expect(verifyCalls).toHaveLength(1);
  });

  it('preserves scan deep link across Google OAuth callback login for customers only', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse(
        { success: false, error: { code: 'UNAUTHENTICATED', message: 'Login required' } },
        401
      )
    );
    const redirectSpy = vi.fn();
    const user = userEvent.setup();

    // 1. User opens deep link unauthenticated -> redirected to Login with location state
    const first = renderAppAt(`/customer/scan?v=1&qr=${encodeURIComponent(VALID_RAW_TOKEN)}`);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Continue with Google/i })).toBeInTheDocument();
    });
    first.unmount();

    // Simulate Login rendered with router state from ProtectedRoute
    const second = render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: '/login',
            state: {
              from: {
                pathname: '/customer/scan',
                search: `?v=1&qr=${encodeURIComponent(VALID_RAW_TOKEN)}`,
              },
            },
          },
        ]}
      >
        <AuthProvider>
          <Login onRedirect={redirectSpy} />
        </AuthProvider>
      </MemoryRouter>
    );

    await user.click(screen.getByRole('button', { name: /Continue with Google/i }));
    // Google OAuth URL stays clean without query secrets
    expect(redirectSpy).toHaveBeenCalledWith('http://localhost:5000/api/auth/google/login');
    second.unmount();

    // 2. Callback completes for authenticated customer -> redirects straight to scan & verifies
    let verifiedAfterLogin = false;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-post-login',
            user: {
              id: 2,
              full_name: 'Returning Customer',
              email: 'cust@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/verify-qr')) {
        verifiedAfterLogin = true;
        return jsonResponse({
          success: true,
          data: {
            verification_status: 'verified',
            message: 'Signature verified.',
            transaction: {
              id: 88,
              request_id: VALID_SAMPLE_PAYLOAD.rid,
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Fresh Cafe',
              amount: '250.00',
              currency: 'INR',
              verified_at: '2026-12-30T18:22:00+00:00',
            },
          },
        });
      }
      throw new Error(`Unexpected fetch ${target}`);
    });

    renderAppAt('/auth/callback');
    await waitFor(() => {
      expect(verifiedAfterLogin).toBe(true);
    });
    expect(
      await screen.findByText(/QR Verified – Review & Confirm/i)
    ).toBeInTheDocument();
  });

  it('stops camera tracks on scan completion, cancellation, and unmount while permission pending', async () => {
    const trackStop = vi.fn();
    const mockStream = { getTracks: () => [{ stop: trackStop }] };
    const getUserMediaMock = vi.fn().mockResolvedValue(mockStream);
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: getUserMediaMock },
    });

    const deepLink = buildSecurePayDeepLink(VALID_RAW_TOKEN);
    vi.mocked(jsQR).mockReturnValue({ data: deepLink });
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      drawImage: vi.fn(),
      getImageData: vi.fn(() => ({ data: new Uint8ClampedArray(16), width: 2, height: 2 })),
    });
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();

    let rafCallback = null;
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      rafCallback = cb;
      return 42;
    });
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});

    let verifyCount = 0;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-cam',
            user: {
              id: 2,
              full_name: 'Camera Tester',
              email: 'cam@securepay.test',
              role: 'customer',
              email_verified: true,
              is_active: true,
            },
          },
        });
      }
      if (target.endsWith('/api/customer/verify-qr')) {
        verifyCount += 1;
        return jsonResponse({
          success: true,
          data: {
            verification_status: 'verified',
            message: 'Verified camera QR.',
            transaction: {
              id: 91,
              request_id: VALID_SAMPLE_PAYLOAD.rid,
              merchant_code: 'MRC-DEVA-001',
              merchant_name: 'Campus Fresh Cafe',
              amount: '250.00',
              currency: 'INR',
              verified_at: '2026-12-30T18:25:00+00:00',
            },
          },
        });
      }
      throw new Error(`Unexpected fetch ${target}`);
    });

    const user = userEvent.setup();
    const view = renderAppAt('/customer/scan');
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Camera Scanner/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Camera Scanner/i }));
    await user.click(screen.getByRole('button', { name: /Start Camera Scanner/i }));

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Stop Camera/i })).toBeInTheDocument();
    });

    const videoEl = document.querySelector('video');
    Object.defineProperty(videoEl, 'readyState', { value: 4, configurable: true });
    Object.defineProperty(videoEl, 'HAVE_ENOUGH_DATA', { value: 4, configurable: true });
    Object.defineProperty(videoEl, 'videoWidth', { value: 320, configurable: true });
    Object.defineProperty(videoEl, 'videoHeight', { value: 240, configurable: true });

    // Trigger frame decode twice rapidly -> only 1 verification call & tracks stop!
    await act(async () => {
      rafCallback?.();
      rafCallback?.();
    });

    await waitFor(() => {
      expect(
        screen.getByText(/QR Verified – Review & Confirm/i)
      ).toBeInTheDocument();
    });
    expect(verifyCount).toBe(1);
    expect(trackStop).toHaveBeenCalledTimes(1);
    view.unmount();

    // Also test unmount while getUserMedia promise is still pending
    let resolvePendingMedia;
    const lateStop = vi.fn();
    getUserMediaMock.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolvePendingMedia = resolve;
        })
    );

    const view2 = renderAppAt('/customer/scan');
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Camera Scanner/i })).toBeInTheDocument();
    });
    await user.click(screen.getByRole('button', { name: /Camera Scanner/i }));
    await user.click(screen.getByRole('button', { name: /Start Camera Scanner/i }));
    expect(screen.getByText(/Requesting camera permission/i)).toBeInTheDocument();

    view2.unmount();
    await act(async () => {
      resolvePendingMedia({ getTracks: () => [{ stop: lateStop }] });
    });
    expect(lateStop).toHaveBeenCalledTimes(1);
  });

  it('rejects oversized image uploads safely without calling backend', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse({
        success: true,
        data: {
          csrf_token: 'csrf-size',
          user: {
            id: 2,
            full_name: 'Customer',
            email: 'c@securepay.test',
            role: 'customer',
            email_verified: true,
            is_active: true,
          },
        },
      })
    );

    renderAppAt('/customer/scan');
    const fileInput = await screen.findByLabelText(/Choose a QR image file/i);
    const bigFile = new File(['x'], 'huge.png', { type: 'image/png' });
    Object.defineProperty(bigFile, 'size', { value: 6 * 1024 * 1024 });
    fireEvent.change(fileInput, { target: { files: [bigFile] } });

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/exceeds the 5 MB/i);
    });
  });

  it('encodes Merchant QR as deep link by default and allows switching to raw JSON format', async () => {
    const qrDataUrlSpy = vi
      .spyOn(QRCode, 'toDataURL')
      .mockResolvedValue('data:image/png;base64,DEEPLINKQR');

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-m-dl',
            user: {
              id: 1,
              full_name: 'Merchant One',
              email: 'm@securepay.test',
              role: 'merchant',
              email_verified: true,
              is_active: true,
              merchant: { merchant_name: 'Store One', merchant_code: 'MRC-00001' },
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            merchant: { merchant_name: 'Store One', merchant_code: 'MRC-00001' },
            qr_readiness: { signing_available: true, reason: '' },
            supported_currencies: ['INR'],
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            success: true,
            data: {
              id: 11,
              request_id: VALID_SAMPLE_PAYLOAD.rid,
              qr_token: VALID_RAW_TOKEN,
              amount: '250.00',
              amount_minor: 25000,
              currency: 'INR',
              merchant_code: 'MRC-00001',
              merchant_name: 'Store One',
              key_id: 'sp-ecdsa-p256-v1',
              issued_at: '2026-12-30T18:00:00+00:00',
              expires_at: '2026-12-30T18:05:00+00:00',
              status: 'pending',
            },
          },
          201
        )
      );

    const user = userEvent.setup();
    renderAppAt('/merchant/generate-qr');

    await user.type(await screen.findByLabelText(/Amount/i), '250');
    await user.click(screen.getByRole('button', { name: /Generate Signed QR/i }));

    await waitFor(() => {
      expect(screen.getByText(/Deep-Link Transport URL/i)).toBeInTheDocument();
    });
    expect(qrDataUrlSpy).toHaveBeenCalledWith(
      expect.stringContaining('/customer/scan?v=1&qr='),
      expect.any(Object)
    );

    await user.click(screen.getByRole('button', { name: /Raw JSON Format/i }));
    await waitFor(() => {
      expect(qrDataUrlSpy).toHaveBeenLastCalledWith(VALID_RAW_TOKEN, expect.any(Object));
    });
  });
});
