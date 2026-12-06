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
  verify,
  echo,
}: {
  candidates: Schema["Belief"][];
  now: string | null;
  pending: boolean;
  loading: boolean;
  error?: string;
  guided?: boolean;
  verify: () => void;
  echo: (source: EchoSource) => void;
}) {
  const source = goldEchoSource(candidates);
  const tier = valueLabel(source?.value.trim() ?? "gold", loyaltyAttribute);

  return (
    <section
      aria-label="Current loyalty evidence"
      className="space-y-2.5 rounded-lg border border-stone-200 bg-white p-3 sm:p-4"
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
        <p className="text-xs text-stone-700">
          Echo is available for the unverified {tier} claim while it has one
          independent root.
        </p>
      )}
      {loading && (
        <p role="status" className="text-sm text-stone-700">
          Loading loyalty evidence…
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-800">
          {error}
        </p>
      )}
      {candidates.map((candidate) => (
        <BeliefDetails key={candidate.id} belief={candidate} now={now} />
      ))}
    </section>
  );
}
