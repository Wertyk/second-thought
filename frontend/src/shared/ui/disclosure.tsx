import { ChevronDown } from "lucide-react";
import type { ReactNode } from "react";

export function Disclosure({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <details className="group/disclosure border border-rule">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2 text-sm font-medium">
        {label}
        <ChevronDown
          aria-hidden="true"
          size={16}
          className="group-open/disclosure:rotate-180"
        />
      </summary>
      <div className="space-y-3 border-t border-rule px-3 py-2 text-sm">
        {children}
      </div>
    </details>
  );
}
