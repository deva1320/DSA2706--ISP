import { Loader2, QrCode } from 'lucide-react';

export function LoadingScreen({ message = 'Verifying SecurePay session...' }) {
  return (
    <div className="min-h-screen bg-[#F7F7FA] flex items-center justify-center p-6">
      <div className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card px-8 py-7 flex flex-col items-center gap-3.5 max-w-sm w-full text-center">
        <div className="w-12 h-12 rounded-2xl bg-[#5F259F] text-white flex items-center justify-center shadow-sm">
          <QrCode className="w-6 h-6 text-white" />
        </div>
        <div className="flex items-center gap-2 text-[#172033] font-medium text-sm">
          <Loader2 className="w-4 h-4 animate-spin text-[#5F259F]" />
          <span>{message}</span>
        </div>
      </div>
    </div>
  );
}
