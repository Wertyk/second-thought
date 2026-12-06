import { ShieldCheck, ShieldQuestionMark } from "lucide-react";
import type { components } from "@/shared/api/schema";
import { ageLabel, label, valueLabel } from "@/shared/lib/format";
import { BeliefState } from "./belief-state";
import { OpinionBar } from "./opinion-bar";

type Belief = components["schemas"]["ReliedOn"];

const rootLabels: Record<string, string> = {
  sor: "a system of record",
  verify: "a verification",
};

export function BeliefDetails({
  belief,
  now,
}: {
  belief: Belief;
  now: string | null;
}) {
  const verified = belief.roots.some((root) => root.verified);
  const VerificationIcon = verified ? ShieldCheck : ShieldQuestionMark;
  const newest = belief.roots.reduce<string | null>(
    (current, root) =>
      current === null || Date.parse(root.observed_at) > Date.parse(current)
        ? root.observed_at
        : current,
    null,
  );
  const relativeAge = newest && now && ageLabel(newest, now);
  const gate = belief.gate;
  const blockedState = gate?.forbidden_states.includes(belief.state);
  const requiredRoots = gate?.required_root_kinds.map(
    (kind) => rootLabels[kind] ?? label(kind),
  );

  return (
    <div className="space-y-1.5 rounded-md border border-stone-200 bg-white p-2.5">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <h4 className="min-w-0 text-sm wrap-break-word">
          <span className="text-stone-600">{label(belief.attribute)} </span>
          <strong className="font-semibold">
            {valueLabel(belief.value, belief.attribute)}
          </strong>
        </h4>
        <BeliefState state={belief.state} />
      </div>
      <OpinionBar {...belief} />
      {(blockedState || (requiredRoots && requiredRoots.length > 0)) && (
        <p className="text-xs text-stone-700">
          {blockedState && `${belief.state} blocks this action.`}{" "}
          {requiredRoots &&
            requiredRoots.length > 0 &&
            `Needs evidence from ${requiredRoots.join(" or ")}.`}
        </p>
      )}
      <p className="flex flex-wrap items-baseline gap-x-2 text-xs font-semibold tabular-nums">
        <span>
          {belief.mentions} {belief.mentions === 1 ? "mention" : "mentions"} ·{" "}
          {belief.independent_roots} independent{" "}
          {belief.independent_roots === 1 ? "root" : "roots"}
        </span>
        <span className="inline-flex items-center gap-1 font-normal text-stone-700">
          <VerificationIcon aria-hidden="true" size={14} />
          {verified ? "Verified source" : "Unverified"}
        </span>
      </p>
      <p className="text-xs text-stone-700">
        Last evidence{" "}
        {relativeAge && newest ? (
          <time dateTime={newest} title={newest}>
            {relativeAge}
          </time>
        ) : (
          `${Number(belief.freshness.age_days.toFixed(1))} days ago`
        )}
        {belief.freshness.half_life_days !== null &&
          ` · ${belief.freshness.half_life_days}d half-life`}
      </p>
      {belief.roots.length > 0 && (
        <ul aria-label="Sources" className="flex flex-wrap gap-1.5">
          {belief.roots.map((root) => (
            <li
              key={root.id}
              className="rounded border border-stone-200 bg-stone-50 px-1.5 py-0.5 text-xs text-stone-800"
            >
              {label(root.channel)} · {root.event_id} ·{" "}
              {root.verified ? "verified" : "unverified"}
            </li>
          ))}
        </ul>
      )}
      {belief.would_change_my_mind.length > 0 && (
        <div className="text-xs text-stone-700">
          <p className="font-semibold text-stone-900">
            What would change my mind
          </p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {belief.would_change_my_mind.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
