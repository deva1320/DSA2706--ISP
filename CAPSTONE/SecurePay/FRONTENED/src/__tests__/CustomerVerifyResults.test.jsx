import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { CustomerScanQR } from '../pages/customer/CustomerScanQR';
import { clearCsrfToken } from '../services/api';

vi.mock('jsqr', () => ({
  default: vi.fn(() => ({ data: '{"p":{"ver":1},"s":"mock-sig"}' })),
}));

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function mockImageDecodeEnvironment() {
  Object.defineProperty(URL, 'createObjectURL', {
    configurable: true,
    writable: true,
    value: vi.fn(() => 'blob:mock-qr'),
  });
  Object.defineProperty(URL, 'revokeObjectURL', {
    configurable: true,
    writable: true,
    value: vi.fn(),
  });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    drawImage: vi.fn(),
    getImageData: vi.fn(() => ({ data: new Uint8ClampedArray(16), width: 2, height: 2 })),
  });

  class MockImage {
    set src(_val) {
      this.width = 20;
      this.height = 20;
      setTimeout(() => this.onload?.(), 0);
    }
  }
  vi.stubGlobal('Image', MockImage);
}

describe('CustomerScanQR Verification Result States', () => {
  it('renders Verified, Invalid Signature, Expired, Replay, and Unavailable states accurately', async () => {
    clearCsrfToken();
    mockImageDecodeEnvironment();

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-verify',
            user: { id: 2, role: 'customer', email: 'c@test', is_active: true },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          success: true,
          data: {
            verification_status: 'verified',
            message: 'Signature verified and nonce consumed.',
            transaction: {
              id: 1,
              request_id: 'rid-1',
              merchant_code: 'MRC-00001',
              merchant_name: 'Deva Store',
              amount: '250.00',
              currency: 'INR',
              key_id: 'sp-ecdsa-p256-v1',
              verified_at: '2026-12-29T12:00:00+00:00',
            },
          },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'INVALID_SIGNATURE', message: 'Tampered QR.' } },
          400
        )
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'EXPIRED_REQUEST', message: 'QR expired.' } },
          410
        )
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'REPLAY_DETECTED', message: 'Already used.' } },
          409
        )
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { success: false, error: { code: 'DATABASE_ERROR', message: 'Service down.' } },
          503
        )
      );

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <CustomerScanQR />
        </AuthProvider>
      </MemoryRouter>
    );

    const upload = () => {
      const input = screen.getByLabelText(/Choose a QR image file/i);
      const file = new File(['png'], 'qr.png', { type: 'image/png' });
      fireEvent.change(input, { target: { files: [file] } });
    };

    // 1. Verified -> Confirmation Panel (never claims Payment Successful prematurely)
    upload();
    await waitFor(() => {
      expect(screen.getByText(/QR Verified – Review & Confirm/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/^Payment Successful$/i)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Pay$/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Cancel$/i })).toBeInTheDocument();
    expect(screen.getByText(/no real money, bank, or UPI transfer will occur/i)).toBeInTheDocument();
    expect(screen.queryByText('sp-ecdsa-p256-v1')).not.toBeInTheDocument();

    // 2. Invalid signature
    await user.click(screen.getByRole('button', { name: /Scan Another QR/i }));
    upload();
    await waitFor(() => {
      expect(screen.getByText(/Invalid signature detected/i)).toBeInTheDocument();
    });

    // 3. Expired
    await user.click(screen.getByRole('button', { name: /Scan Another QR/i }));
    upload();
    await waitFor(() => {
      expect(screen.getByText(/Expired payment request/i)).toBeInTheDocument();
    });

    // 4. Replay detected
    await user.click(screen.getByRole('button', { name: /Scan Another QR/i }));
    upload();
    await waitFor(() => {
      expect(screen.getByText(/Already used \/ replay detected/i)).toBeInTheDocument();
    });

    // 5. Unavailable
    await user.click(screen.getByRole('button', { name: /Scan Another QR/i }));
    upload();
    await waitFor(() => {
      expect(screen.getByText(/Verification unavailable/i)).toBeInTheDocument();
    });
  });
});

