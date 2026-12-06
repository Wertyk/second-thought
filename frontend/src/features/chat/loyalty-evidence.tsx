import { Copy, ShieldCheck } from "lucide-react";
import { BeliefDetails } from "@/entities/belief/belief-details";
import type { components } from "@/shared/api/schema";
import { valueLabel } from "@/shared/lib/format";
import { type EchoSource, goldEchoSource, loyaltyAttribute } from "./chat-data";

type Schema = components["schemas"];

export function LoyaltyEvidence({
  candidates,
  now,
  pending,
  loading,
  error,
  guided,
  presenter = false,
  verify,
  echo,
}: {
  candidates: Schema["Belief"][];
  now: string | null;
  pending: boolean;
  loading: boolean;
  error?: string;
  guided?: boolean;
  presenter?: boolean;
  verify: () => void;
  echo: (source: EchoSource) => void;
}) {
  const source = goldEchoSource(candidates);
  const tier = valueLabel(source?.value.trim() ?? "gold", loyaltyAttribute);

  return (
    <section
      aria-label="Current loyalty evidence"
      data-presenter-focus={presenter ? "loyalty" : undefined}
      className="space-y-2.5 border border-rule bg-ground p-3 sm:p-4"
    >
      <h3 className="text-sm font-semibold">Current loyalty evidence</h3>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={pending}
          onClick={verify}
          data-tour-highlight={guided}
          className="chat-control"
        >
          <ShieldCheck aria-hidden="true" size={15} /> Verify with loyalty
          system
        </button>
        <button
          type="button"
          disabled={pending || !source}
          onClick={() => source && echo(source)}
          className="chat-control"
        >
          <Copy aria-hidden="true" size={15} /> Echo {tier} 10×
        </button>
      </div>
      {!source && candidates.length > 0 && (
        <p className="text-xs text-body">
          Echo is available for the unverified {tier} claim while it has one
          independent root.
        </p>
      )}
      {loading && (
        <p role="status" className="text-sm text-body">
          Loading loyalty evidence…
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-doubt">
          {error}
        </p>
      )}
      <div
        className={
          presenter && candidates.length > 1
            ? "grid items-start gap-3 lg:grid-cols-2"
            : "space-y-2"
        }
      >
        {candidates.map((candidate) => (
          <BeliefDetails key={candidate.id} belief={candidate} now={now} />
        ))}
      </div>
    </section>
  );
}
