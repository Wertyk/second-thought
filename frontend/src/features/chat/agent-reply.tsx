import type { components } from "@/shared/api/schema";
import { label, percent } from "@/shared/lib/format";

type TurnResult = components["schemas"]["TurnResult"];

export function AgentReply({
  answer,
  baseline = false,
}: {
  answer?: TurnResult | null;
  baseline?: boolean;
}) {
  const belief = baseline ? answer?.receipt.relied_on[0] : undefined;

  return (
    <div
      className={`space-y-2 rounded-lg border px-3 py-3 sm:px-4 ${baseline ? "border-stone-200 bg-white" : "border-teal-200 bg-teal-50/65"}`}
    >
      <p
        aria-live="polite"
        className="leading-relaxed wrap-break-word whitespace-pre-wrap"
      >
        {answer?.reply ?? "This agent did not return an answer."}
      </p>
      {belief && (
        <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm tabular-nums">
          <strong className="text-xl">{percent(belief.p)}</strong>
          <span className="text-stone-700">
            confidence · {label(belief.attribute)}
          </span>
        </p>
      )}
    </div>
  );
}
