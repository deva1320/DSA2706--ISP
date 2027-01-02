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

describe('Admin Filter Toolbar Alignment & Clear Filters Behavior', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
    resetConnectionStatus();
  });

  it('places Clear Filters inside the flex-wrap Audit Logs toolbar and resets all filters cleanly', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-audit-bar',
            user: { id: 1, full_name: 'Devachary', role: 'admin', is_active: true },
          },
        });
      }
      if (target.includes('/api/admin/audit-logs')) {
        const isFiltered = target.includes('action=') || target.includes('user_id=') || target.includes('q=');
        return jsonResponse({
          success: true,
          data: {
            items: isFiltered
              ? []
              : [
                  {
                    id: 1,
                    user_id: 3,
                    action: 'merchant.qr_created',
                    details: { request_id: 'req-audit-unfiltered-1' },
                    created_at: '2027-01-02T10:00:00+00:00',
                  },
                ],
            total: isFiltered ? 0 : 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/admin/audit-logs');

    await waitFor(() => {
      expect(screen.getByText('req-audit-unfiltered-1')).toBeInTheDocument();
    });

    const toolbar = screen.getByTestId('audit-logs-filter-toolbar');
    expect(toolbar.className).toContain('flex');
    expect(toolbar.className).toContain('flex-wrap');
    expect(toolbar.className).toContain('items-end');

    const clearBtn = within(toolbar).getByRole('button', { name: /Clear Filters/i });
    expect(clearBtn.parentElement).toBe(toolbar);
    expect(clearBtn).toBeDisabled();

    const toDate = within(toolbar).getByLabelText(/To Date/i);
    expect(toDate.closest('div').parentElement).toBe(toolbar);
    expect(toDate.closest('div')).not.toContainElement(clearBtn);

    const searchInput = within(toolbar).getByLabelText(/Search Action/i);
    const actionSelect = within(toolbar).getByLabelText(/Event Type/i);
    const actorInput = within(toolbar).getByLabelText(/Actor User ID/i);
    await user.type(searchInput, 'qr_verified');
    await user.selectOptions(actionSelect, 'customer.qr_verified');
    await user.type(actorInput, '13');

    await waitFor(() => {
      expect(screen.getByText(/No audit events found/i)).toBeInTheDocument();
    });

    expect(clearBtn).toBeEnabled();
    await user.click(clearBtn);

    expect(searchInput).toHaveValue('');
    expect(actionSelect).toHaveValue('');
    expect(actorInput).toHaveValue(null);
    expect(clearBtn).toBeDisabled();

    await waitFor(() => {
      expect(screen.getByText('req-audit-unfiltered-1')).toBeInTheDocument();
    });
  });

  it('places Clear Filters inside the flex-wrap Login History toolbar and resets all filters cleanly', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-login-bar',
            user: { id: 1, full_name: 'Devachary', role: 'admin', is_active: true },
          },
        });
      }
      if (target.includes('/api/admin/login-history')) {
        const isFiltered = target.includes('event_type=') || target.includes('q=');
        return jsonResponse({
          success: true,
          data: {
            items: isFiltered
              ? []
              : [
                  {
                    id: 1,
                    user_id: 2,
                    user_email: 'user-unfiltered@securepay.test',
                    event_type: 'login_success',
                    occurred_at: '2027-01-02T10:00:00+00:00',
                  },
                ],
            total: isFiltered ? 0 : 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/admin/login-history');

    await waitFor(() => {
      expect(screen.getByText('user-unfiltered@securepay.test')).toBeInTheDocument();
    });

    const toolbar = screen.getByTestId('login-history-filter-toolbar');
    expect(toolbar.className).toContain('flex');
    expect(toolbar.className).toContain('flex-wrap');
    expect(toolbar.className).toContain('items-end');

    const clearBtn = within(toolbar).getByRole('button', { name: /Clear Filters/i });
    expect(clearBtn.parentElement).toBe(toolbar);
    expect(clearBtn).toHaveTextContent('Clear Filters');
    expect(clearBtn).toBeDisabled();

    const toDate = within(toolbar).getByLabelText(/To Date/i);
    expect(toDate.closest('div').parentElement).toBe(toolbar);
    expect(toDate.closest('div')).not.toContainElement(clearBtn);

    const searchInput = within(toolbar).getByLabelText(/Search Email/i);
    const eventSelect = within(toolbar).getByLabelText(/Event Type/i);
    await user.type(searchInput, 'logout');
    await user.selectOptions(eventSelect, 'logout');

    await waitFor(() => {
      expect(screen.getByText(/No login events recorded/i)).toBeInTheDocument();
    });

    expect(clearBtn).toBeEnabled();
    await user.click(clearBtn);

    expect(searchInput).toHaveValue('');
    expect(eventSelect).toHaveValue('');
    expect(clearBtn).toBeDisabled();

    await waitFor(() => {
      expect(screen.getByText('user-unfiltered@securepay.test')).toBeInTheDocument();
    });
  });

  it('places Clear Filters inside the flex-wrap Transactions toolbar and resets all filters cleanly', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith('/api/auth/me')) {
        return jsonResponse({
          success: true,
          data: {
            csrf_token: 'csrf-tx-bar',
            user: { id: 1, full_name: 'Devachary', role: 'admin', is_active: true },
          },
        });
      }
      if (target.includes('/api/admin/transactions')) {
        const isFiltered = target.includes('status=') || target.includes('customer_id=') || target.includes('q=');
        return jsonResponse({
          success: true,
          data: {
            items: isFiltered
              ? []
              : [
                  {
                    id: 30,
                    request_id: 'req-tx-unfiltered-30',
                    merchant_code: 'MRC-00003',
                    customer_id: 13,
                    amount: '321.00',
                    currency: 'INR',
                    status: 'completed',
                    created_at: '2027-01-02T15:08:47+00:00',
                  },
                ],
            total: isFiltered ? 0 : 1,
            page: 1,
            per_page: 15,
            total_pages: 1,
          },
        });
      }
      return jsonResponse({ success: true, data: {} });
    });

    const user = userEvent.setup();
    renderAppAt('/admin/transactions');

    await waitFor(() => {
      expect(screen.getByText('req-tx-unfiltered-30')).toBeInTheDocument();
    });

    const toolbar = screen.getByTestId('transactions-filter-toolbar');
    expect(toolbar.className).toContain('flex');
    expect(toolbar.className).toContain('flex-wrap');
    expect(toolbar.className).toContain('items-end');

    const clearBtn = within(toolbar).getByRole('button', { name: /Clear Filters/i });
    expect(clearBtn.parentElement).toBe(toolbar);
    expect(clearBtn).toBeDisabled();

    const toDate = within(toolbar).getByLabelText(/To Date/i);
    expect(toDate.closest('div').parentElement).toBe(toolbar);
    expect(toDate.closest('div')).not.toContainElement(clearBtn);

    const searchInput = within(toolbar).getByLabelText(/Search Request ID/i);
    const customerInput = within(toolbar).getByLabelText(/Customer ID/i);
    const statusSelect = within(toolbar).getByLabelText(/^Status$/i);
    await user.type(searchInput, 'MRC-00003');
    await user.type(customerInput, '13');
    await user.selectOptions(statusSelect, 'cancelled');

    await waitFor(() => {
      expect(screen.getByText(/No transactions recorded/i)).toBeInTheDocument();
    });

    expect(clearBtn).toBeEnabled();
    await user.click(clearBtn);

    expect(searchInput).toHaveValue('');
    expect(customerInput).toHaveValue(null);
    expect(statusSelect).toHaveValue('');
    expect(clearBtn).toBeDisabled();

    await waitFor(() => {
      expect(screen.getByText('req-tx-unfiltered-30')).toBeInTheDocument();
    });
  });
});
