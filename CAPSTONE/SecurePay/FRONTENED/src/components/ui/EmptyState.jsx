export function EmptyState({ icon: Icon, title, description, action }) {
  return (
    <div className="bg-white border border-dashed border-[#E8E8EF] rounded-2xl p-8 sm:p-10 text-center flex flex-col items-center">
      {Icon && (
        <div className="w-12 h-12 rounded-xl bg-[#F3EAFE] border border-[#7B3FC6]/20 text-[#5F259F] flex items-center justify-center mb-4">
          <Icon className="w-6 h-6" />
        </div>
      )}
      <h3 className="text-base font-semibold text-[#172033]">{title}</h3>
      {description && (
        <p className="text-sm text-[#697386] mt-1.5 max-w-md">{description}</p>
      )}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}
