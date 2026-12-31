import { memo } from 'react';

export const PageHeader = memo(function PageHeader({
  title,
  description,
  badge,
  action,
}) {
  return (
    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
      <div>
        <div className="flex items-center gap-2.5 flex-wrap">
          <h2 className="text-xl sm:text-2xl font-bold text-[#172033] tracking-tight">
            {title}
          </h2>
          {badge && (
            <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[#F3EAFE] text-[#5F259F] border border-[#7B3FC6]/20">
              {badge}
            </span>
          )}
        </div>
        {description && (
          <p className="text-sm text-[#697386] mt-1 max-w-2xl">{description}</p>
        )}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
});
