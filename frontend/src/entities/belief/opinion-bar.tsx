import type { components } from "@/shared/api/schema";
import { percent } from "@/shared/lib/format";

type Opinion = { b: number; u: number; d: number; p: number };
type Gate = components["schemas"]["GateRequirement"];

export function OpinionBar({
  b,
  u,
  d,
  p,
  gate,
  prominent = false,
}: Opinion & { gate?: Gate | null; prominent?: boolean }) {
  const segments = [
    { label: "Support", value: b, styles: "bg-verified" },
    { label: "Unknown", value: u, styles: "bg-offset opinion-unknown" },
    { label: "Against", value: d, styles: "bg-doubt" },
  ];

  return (
    <div className="space-y-1.5 tabular-nums">
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <span
          className={
            prominent
              ? "font-display text-4xl leading-none font-medium text-ink"
              : "font-mono text-sm font-bold text-ink"
          }
          data-testid="projected-probability"
        >
          {percent(p)}
        </span>
        <span className="text-xs text-body">best guess (P)</span>
      </p>
      <div
        aria-hidden="true"
        data-testid="opinion-bar"
        className="flex h-2.5 overflow-hidden border border-hatch"
      >
        {segments.map(({ label, value, styles }) => (
          <span
            key={label}
            className={styles}
            style={{ flexGrow: value, flexBasis: 0 }}
          />
        ))}
      </div>
      <ul className="flex flex-wrap gap-x-3 gap-y-1 font-mono text-[0.6875rem] tracking-[0.08em] text-body uppercase">
        {segments.map(({ label, value, styles }) => (
          <li key={label} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className={`size-2.5 border border-hatch ${styles}`}
            />
            <span>
              {percent(value)} {label.toLowerCase()}
            </span>
          </li>
        ))}
      </ul>
      {gate && (
        <p className="text-xs text-body">
          Needs ≥ {percent(gate.p_min)}
          {gate.max_u !== null && ` and ≤ ${percent(gate.max_u)} unknown`} · has{" "}
          {percent(p)}
          {gate.max_u !== null && ` / ${percent(u)}`} →{" "}
          <strong className="font-semibold">
            {gate.met ? "met" : "not met"}
          </strong>
        </p>
      )}
    </div>
  );
}
