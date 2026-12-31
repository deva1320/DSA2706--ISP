export function StatGridSkeleton({ count = 3 }) {
  const gridCols =
    count >= 4 ? 'sm:grid-cols-2 lg:grid-cols-4' : 'sm:grid-cols-3';
  return (
    <div className={`grid grid-cols-1 ${gridCols} gap-4`} aria-busy="true">
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-5 flex items-start gap-4"
        >
          <div className="w-11 h-11 rounded-xl bg-slate-200/70 motion-safe:animate-pulse shrink-0" />
          <div className="flex-1 space-y-2">
            <div className="h-3 w-24 rounded bg-slate-200/70 motion-safe:animate-pulse" />
            <div className="h-6 w-16 rounded bg-slate-200/70 motion-safe:animate-pulse" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function TableSkeleton({ rows = 5 }) {
  return (
    <div
      className="bg-white border border-slate-200 rounded-2xl shadow-card p-5 space-y-3"
      aria-busy="true"
      aria-label="Loading content"
    >
      <div className="h-4 w-48 rounded bg-slate-200/70 motion-safe:animate-pulse" />
      <div className="space-y-2.5 pt-2">
        {Array.from({ length: rows }).map((_, idx) => (
          <div
            key={idx}
            className="h-10 w-full rounded-lg bg-slate-100 motion-safe:animate-pulse"
          />
        ))}
      </div>
    </div>
  );
}

export function PageSkeleton() {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading page">
      <div className="space-y-2">
        <div className="h-7 w-56 rounded-lg bg-slate-200/80 motion-safe:animate-pulse" />
        <div className="h-4 w-80 max-w-full rounded bg-slate-200/60 motion-safe:animate-pulse" />
      </div>
      <StatGridSkeleton count={3} />
      <TableSkeleton rows={4} />
    </div>
  );
}

