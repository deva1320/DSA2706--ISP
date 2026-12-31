export function formatRoleLabel(role) {
  switch (role) {
    case 'customer':
      return 'Customer (User)';
    case 'merchant':
      return 'Merchant';
    case 'admin':
      return 'Admin';
    default:
      return role || 'Unknown';
  }
}

export function RoleBadge({ role }) {
  const styles = {
    customer: 'bg-[#F7F7FA] text-[#172033] border-[#E8E8EF]',
    merchant: 'bg-[#F3EAFE] text-[#5F259F] border-[#7B3FC6]/30',
    admin: 'bg-[#111827] text-white border-[#111827]',
  };

  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
        styles[role] || styles.customer
      }`}
    >
      {formatRoleLabel(role)}
    </span>
  );
}

export function AccountStatusBadge({ isActive }) {
  return isActive ? (
    <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium bg-[#159B72]/10 text-[#159B72] border border-[#159B72]/25">
      <span className="w-1.5 h-1.5 rounded-full bg-[#159B72]" />
      Active
    </span>
  ) : (
    <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium bg-[#DC3545]/10 text-[#DC3545] border border-[#DC3545]/25">
      <span className="w-1.5 h-1.5 rounded-full bg-[#DC3545]" />
      Inactive
    </span>
  );
}
