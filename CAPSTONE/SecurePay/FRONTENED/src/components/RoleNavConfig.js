import {
  Activity,
  FileSearch,
  History,
  LayoutDashboard,
  QrCode,
  Receipt,
  ScanLine,
  ShieldAlert,
  Store,
  UserCircle2,
  Users,
} from 'lucide-react';

export const ROLE_NAVIGATION = {
  customer: [
    {
      id: 'customer-overview',
      label: 'Overview',
      to: '/customer',
      icon: LayoutDashboard,
      end: true,
    },
    {
      id: 'customer-scan',
      label: 'Scan QR',
      to: '/customer/scan',
      icon: ScanLine,
    },
    {
      id: 'customer-history',
      label: 'Payment History',
      to: '/customer/history',
      icon: Receipt,
    },
    {
      id: 'customer-profile',
      label: 'Profile',
      to: '/customer/profile',
      icon: UserCircle2,
    },
  ],
  merchant: [
    {
      id: 'merchant-overview',
      label: 'Overview',
      to: '/merchant',
      icon: LayoutDashboard,
      end: true,
    },
    {
      id: 'merchant-generate',
      label: 'Generate QR',
      to: '/merchant/generate-qr',
      icon: QrCode,
    },
    {
      id: 'merchant-requests',
      label: 'QR Requests',
      to: '/merchant/requests',
      icon: Receipt,
    },
    {
      id: 'merchant-transactions',
      label: 'Transactions',
      to: '/merchant/transactions',
      icon: Activity,
    },
    {
      id: 'merchant-profile',
      label: 'Merchant Profile',
      to: '/merchant/profile',
      icon: Store,
    },
  ],
  admin: [
    {
      id: 'admin-overview',
      label: 'Overview',
      to: '/admin',
      icon: LayoutDashboard,
      end: true,
    },
    {
      id: 'admin-users',
      label: 'Users & Roles',
      to: '/admin/users',
      icon: Users,
    },
    {
      id: 'admin-fraud',
      label: 'Fraud Alerts',
      to: '/admin/fraud-alerts',
      icon: ShieldAlert,
    },
    {
      id: 'admin-audit',
      label: 'Audit Logs',
      to: '/admin/audit-logs',
      icon: FileSearch,
    },
    {
      id: 'admin-login-history',
      label: 'Login History',
      to: '/admin/login-history',
      icon: History,
    },
    {
      id: 'admin-transactions',
      label: 'Transactions',
      to: '/admin/transactions',
      icon: Receipt,
    },
    {
      id: 'admin-system',
      label: 'System Overview',
      to: '/admin/system',
      icon: Activity,
    },
  ],
};
