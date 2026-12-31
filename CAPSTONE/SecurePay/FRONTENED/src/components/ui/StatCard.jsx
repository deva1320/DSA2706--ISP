import { memo } from 'react';

export const StatCard = memo(function StatCard({
  icon: Icon,
  label,
  value,
  caption,
  accent = 'purple',
}) {
  const accentStyles = {
    purple: 'bg-[#F3EAFE] text-[#5F259F]',
    blue: 'bg-[#F3EAFE] text-[#5F259F]',
    emerald: 'bg-[#159B72]/10 text-[#159B72]',
    amber: 'bg-[#D99A23]/12 text-[#D99A23]',
    danger: 'bg-[#DC3545]/10 text-[#DC3545]',
    navy: 'bg-[#111827] text-white',
    slate: 'bg-[#172033] text-white',
  };

  return (
    <div className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-5 flex items-start gap-4 transition-shadow hover:shadow-md">
      {Icon && (
        <div
          className={`w-11 h-11 rounded-xl flex items-center justify-center shrink-0 ${
            accentStyles[accent] || accentStyles.purple
          }`}
        >
          <Icon className="w-5 h-5" />
        </div>
      )}
      <div className="min-w-0">
        <p className="text-xs font-semibold uppercase tracking-wider text-[#697386]">
          {label}
        </p>
        <p className="text-2xl font-bold text-[#172033] mt-1 truncate">{value}</p>
        {caption && <p className="text-xs text-[#697386] mt-1">{caption}</p>}
      </div>
    </div>
  );
});
