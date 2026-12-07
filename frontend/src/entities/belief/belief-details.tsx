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
  presenterFocus = false,
}: {
  belief: Belief;
  now: string | null;
  presenterFocus?: boolean;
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
    <div className="space-y-2 border-b border-dashed border-rule-strong pb-2">
      <div
        className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1"
        data-presenter-focus={presenterFocus ? "receipt-state" : undefined}
      >
        <h4 className="min-w-0 text-sm wrap-break-word">
          <span className="text-muted">{label(belief.attribute)} </span>
          <strong className="font-semibold">
            {valueLabel(belief.value, belief.attribute)}
          </strong>
          {belief.scope_kind && belief.scope_ref && (
            <span className="text-muted">
              {" · "}
              {label(belief.scope_kind)} {belief.scope_ref}
            </span>
          )}
        </h4>
        <BeliefState state={belief.state} />
      </div>
      <OpinionBar {...belief} prominent />
      {(blockedState || (requiredRoots && requiredRoots.length > 0)) && (
        <p className="text-xs text-body">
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
        <span className="inline-flex items-center gap-1 font-normal text-body">
          <VerificationIcon aria-hidden="true" size={14} />
          {verified ? "Verified source" : "Unverified"}
        </span>
      </p>
      <p className="text-xs text-body">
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
              className="border border-rule bg-panel px-1.5 py-0.5 font-mono text-xs text-body"
            >
              {label(root.channel)} · {root.event_id} ·{" "}
              {root.verified ? "verified" : "unverified"}
            </li>
          ))}
        </ul>
      )}
      {belief.would_change_my_mind.length > 0 && (
        <div className="text-xs text-body">
          <p className="font-semibold text-ink">What would change my mind</p>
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
