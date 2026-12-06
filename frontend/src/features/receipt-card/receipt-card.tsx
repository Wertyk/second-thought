import { ReceiptText } from "lucide-react";
import type { ReactNode } from "react";
import { BeliefDetails } from "@/entities/belief/belief-details";
import type { components } from "@/shared/api/schema";
import { label, percent, usd, valueLabel } from "@/shared/lib/format";
import { Disclosure } from "@/shared/ui/disclosure";

type Receipt = components["schemas"]["RelianceReceipt"];

function GateDecision({ receipt }: { receipt: Receipt }) {
  const { decision } = receipt;
  const gate =
    receipt.relied_on.find((belief) => belief.gate?.action === decision.action)
      ?.gate ?? receipt.relied_on.find((belief) => belief.gate)?.gate;

  return (
    <div
      className="space-y-1 border-y border-dashed border-rule-strong py-2 text-sm"
      data-presenter-focus="receipt-decision"
    >
      <p className="tabular-nums" data-testid="gate-decision-line">
        <strong
          className={`mr-0.5 px-1.5 py-0.5 font-mono text-xs font-semibold tracking-wider text-ground ${decision.kind === "ACT" ? "bg-verified" : "bg-doubt"}`}
        >
          {decision.kind.replaceAll("_", " ")}
        </strong>
        {gate
          ? ` · ${label(gate.action)} needs ${percent(gate.p_min)}`
          : decision.action && ` · ${label(decision.action)}`}
      </p>
      <p className="text-xs text-body">{label(decision.reason_code)}</p>
    </div>
  );
}

function DecisionDetails({ receipt }: { receipt: Receipt }) {
  const {
    premise_checks: checks,
    branches,
    verification,
    outcome_invariant: invariant,
  } = receipt;

  return (
    <Disclosure label="Branches and verification">
      {checks.length > 0 && (
        <div>
          <h4 className="font-semibold">Premise checks</h4>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            {checks.map((check) => (
              <li key={check.attribute}>
                {check.status === "conflict" || check.status === "outdated" ? (
                  <mark>
                    {label(check.attribute)} (
                    {valueLabel(check.assumed_value, check.attribute)}) ·{" "}
                    {check.status}
                  </mark>
                ) : (
                  <>
                    {label(check.attribute)} (
                    {valueLabel(check.assumed_value, check.attribute)}) ·{" "}
                    {check.status}
                  </>
                )}
                {". "}
                {check.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div>
        <h4 className="font-semibold">Branches</h4>
        {branches.length === 0 ? (
          <p>No branches evaluated.</p>
        ) : (
          <>
            <p>
              {invariant
                ? "Same outcome across branches."
                : "The outcome depends on the branch."}
            </p>
            <ul className="mt-1 list-disc space-y-1 pl-4">
              {branches.map(({ assignment, outcome }) => (
                <li key={JSON.stringify([assignment, outcome])}>
                  {valueLabel(assignment)} → {label(outcome)}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
      <div>
        <h4 className="font-semibold">Verification</h4>
        <p>
          Chosen{" "}
          <strong className="font-medium">
            {verification.chosen ? label(verification.chosen) : "None"}
          </strong>
          {verification.cost !== null &&
            ` · Relative cost ${verification.cost}`}
        </p>
        {verification.rejected.length > 0 && (
          <ul className="mt-1 list-disc space-y-1 pl-4">
            {verification.rejected.map(({ option, reason }) => (
              <li key={option}>
                Rejected {label(option)} · {reason}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Disclosure>
  );
}

function TurnUsage({ calls }: { calls: Receipt["llm"] }) {
  const latency = calls.reduce((total, call) => total + call.latency_ms, 0);
  const cost = calls.reduce((total, call) => total + call.cost_usd, 0);

  return (
    <Disclosure
      label={`${calls.length} model ${calls.length === 1 ? "call" : "calls"} · ${latency} ms · ${usd(cost)}`}
    >
      {calls.length === 0 ? (
        <p>No model calls in this turn.</p>
      ) : (
        <ul className="space-y-1 tabular-nums">
          {calls.map((call, index) => (
            <li key={`${call.hash}:${index}`}>
              {call.prompt} · {call.mode}
              {call.fallback && " (fallback)"} · {call.latency_ms} ms ·{" "}
              {usd(call.cost_usd)}
            </li>
          ))}
        </ul>
      )}
    </Disclosure>
  );
}

export function ReceiptCard({
  receipt,
  now,
  why,
  presenter = false,
}: {
  receipt: Receipt;
  now: string | null;
  why?: ReactNode;
  presenter?: boolean;
}) {
  const [first, ...otherBeliefs] = receipt.relied_on;

  return (
    <section
      aria-label="Reliance receipt"
      className="min-w-0 space-y-2 border border-ink bg-ground p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="inline-flex items-center gap-2 text-2xl">
          <ReceiptText aria-hidden="true" size={16} className="text-verified" />{" "}
          Reliance receipt
        </h3>
        {why}
      </div>
      <GateDecision receipt={receipt} />
      {(receipt.excluded.restricted > 0 || receipt.excluded.revoked > 0) && (
        <p className="text-xs text-body">
          Memory excluded · {receipt.excluded.restricted} restricted ·{" "}
          {receipt.excluded.revoked} forgotten
        </p>
      )}
      {first ? (
        <BeliefDetails belief={first} now={now} presenterFocus={presenter} />
      ) : (
        <p className="text-sm text-body">No beliefs used in this answer.</p>
      )}
      {otherBeliefs.length > 0 && (
        <Disclosure
          label={`${otherBeliefs.length} more ${otherBeliefs.length === 1 ? "belief" : "beliefs"} used`}
        >
          {otherBeliefs.map((belief, index) => (
            <BeliefDetails
              key={`${belief.attribute}:${index}`}
              belief={belief}
              now={now}
            />
          ))}
        </Disclosure>
      )}
      <DecisionDetails receipt={receipt} />
      <TurnUsage calls={receipt.llm} />
    </section>
  );
}
