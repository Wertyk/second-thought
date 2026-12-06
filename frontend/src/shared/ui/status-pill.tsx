import type { LucideIcon } from "lucide-react";

export type StatusAppearance = { icon: LucideIcon; styles: string };

export function StatusPill({
  children,
  appearance: { icon: Icon, styles },
}: {
  children: string;
  appearance: StatusAppearance;
}) {
  return (
    <span
      className={`inline-flex w-fit shrink-0 items-center gap-1.5 border px-2 py-0.5 font-mono text-[0.6875rem] font-semibold tracking-[0.09em] ${styles}`}
    >
      <Icon aria-hidden="true" size={13} strokeWidth={2} />
      {children}
    </span>
  );
}
