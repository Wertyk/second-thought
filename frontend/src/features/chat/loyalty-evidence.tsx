import { Copy, ShieldCheck } from "lucide-react";
import { BeliefDetails } from "@/entities/belief/belief-details";
import type { components } from "@/shared/api/schema";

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
  echo: (root: Schema["EvidenceRoot"]) => void;
}) {
  const gold = candidates.find(
    ({ value, state, roots, independent_roots }) =>
      value === "Gold" &&
      (state === "UNSURE" || state === "LIKELY") &&
      independent_roots === 1 &&
      roots.length === 1 &&
      !roots[0]?.verified,
  );
  const root = gold?.roots[0];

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
          disabled={pending || !root}
          onClick={() => root && echo(root)}
          className="chat-control"
        >
          <Copy aria-hidden="true" size={15} /> Echo it 10×
        </button>
      </div>
      {!root && candidates.length > 0 && (
        <p className="text-xs text-stone-700">
          Echo is available for the unverified Gold claim while it has one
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
