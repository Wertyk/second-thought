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
    <div className="space-y-0.5 rounded-md border border-teal-200 bg-teal-50/60 px-2.5 py-1.5 text-sm">
      <p className="tabular-nums" data-testid="gate-decision-line">
        <strong className="font-semibold text-teal-950">
          {decision.kind.replaceAll("_", " ")}
        </strong>
        {gate
          ? ` · ${label(gate.action)} needs ${percent(gate.p_min)}`
          : decision.action && ` · ${label(decision.action)}`}
      </p>
      <p className="text-xs text-stone-700">{label(decision.reason_code)}</p>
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
                {label(check.attribute)} (
                {valueLabel(check.assumed_value, check.attribute)}) ·{" "}
                {check.status}. {check.reason}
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
}: {
  receipt: Receipt;
  now: string | null;
  why?: ReactNode;
}) {
  const [first, ...otherBeliefs] = receipt.relied_on;

  return (
    <section
      aria-label="Reliance receipt"
      className="space-y-2 rounded-lg border border-stone-200 bg-white p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="inline-flex items-center gap-2 text-sm font-semibold">
          <ReceiptText aria-hidden="true" size={16} className="text-teal-800" />{" "}
          Reliance receipt
        </h3>
        {why}
      </div>
      <GateDecision receipt={receipt} />
      {(receipt.excluded.restricted > 0 || receipt.excluded.revoked > 0) && (
        <p className="text-xs text-stone-700">
          Memory excluded · {receipt.excluded.restricted} restricted ·{" "}
          {receipt.excluded.revoked} forgotten
        </p>
      )}
      {first ? (
        <BeliefDetails belief={first} now={now} />
      ) : (
        <p className="text-sm text-stone-700">
          No beliefs used in this answer.
        </p>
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
