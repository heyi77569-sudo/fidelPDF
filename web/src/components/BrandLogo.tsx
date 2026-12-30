import React from "react";

export function BrandLogo({ compact = false }: { compact?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2 font-extrabold tracking-tight text-[#1d1d1f] select-none">
      <svg viewBox="0 0 64 64" fill="none" className={compact ? "w-6 h-6 shrink-0" : "w-7 h-7 shrink-0"} aria-hidden="true">
        <path d="M22 6h22a7.5 7.5 0 0 1 0 15H30v29.5a7.5 7.5 0 0 1-15 0V13a7 7 0 0 1 7-7Z" fill="#0071E3" />
        <path d="M15 48.5C16.2 42.8 21.8 40 30 40v3.6c-7.4 0-12.5 2.2-15 6.4Z" fill="#0058B0" />
        <path d="M15 48.5C15 35.5 20.8 27 30 27v13.5c-8.2 0-13.2 3.1-15 8Z" fill="#FFD147" />
        <path d="M30 27h14a6.75 6.75 0 0 1 0 13.5H30V27Z" fill="#0FB978" />
      </svg>
      {!compact && (
        <span className="text-[17px] leading-none">
          Fidel<span className="text-[#0fb978]">PDF</span>
        </span>
      )}
    </span>
  );
}
