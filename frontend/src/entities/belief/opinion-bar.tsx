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
}: Opinion & { gate?: Gate | null }) {
  const segments = [
    { label: "Support", value: b, styles: "bg-teal-700" },
    { label: "Unknown", value: u, styles: "bg-stone-100 opinion-unknown" },
    { label: "Against", value: d, styles: "bg-stone-600 opinion-against" },
  ];

  return (
    <div className="space-y-1.5 tabular-nums">
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <span
          className="text-sm font-bold text-stone-950"
          data-testid="projected-probability"
        >
          {percent(p)}
        </span>
        <span className="text-xs text-stone-700">best guess (P)</span>
      </p>
      {gate && (
        <p className="text-xs text-stone-700">
          Needs ≥ {percent(gate.p_min)}
          {gate.max_u !== null && ` and ≤ ${percent(gate.max_u)} unknown`} · has{" "}
          {percent(p)}
          {gate.max_u !== null && ` / ${percent(u)}`} →{" "}
          <strong className="font-semibold">
            {gate.met ? "met" : "not met"}
          </strong>
        </p>
      )}
      <div
        aria-hidden="true"
        data-testid="opinion-bar"
        className="flex h-2.5 overflow-hidden rounded-sm border border-stone-400"
      >
        {segments.map(({ label, value, styles }) => (
          <span
            key={label}
            className={styles}
            style={{ flexGrow: value, flexBasis: 0 }}
          />
        ))}
      </div>
      <ul className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-stone-700">
        {segments.map(({ label, value, styles }) => (
          <li key={label} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className={`size-2.5 rounded-xs border border-stone-400 ${styles}`}
            />
            <span>
              {percent(value)} {label.toLowerCase()}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
