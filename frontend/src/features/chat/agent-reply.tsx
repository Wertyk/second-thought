import { useQuery } from "@tanstack/react-query";
import { inspectorQuery } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";
import { demoDay, label, percent } from "@/shared/lib/format";

type TurnResult = components["schemas"]["TurnResult"];
type ReliedOn = components["schemas"]["ReliedOn"];

function DoubtBanner({
  belief,
  customer,
  now,
}: {
  belief: ReliedOn;
  customer: string;
  now?: string | null;
}) {
  const flag = belief.flags.find(({ event_id }) => event_id) ?? belief.flags[0];
  const causeId = flag?.event_id;
  const memory = useQuery({
    ...inspectorQuery(customer),
    enabled: Boolean(causeId),
    select: (data) =>
      data.events.find(
        ({ id, status }) => id === causeId && status === "recorded",
      ),
  });
  const event = memory.data;

  return (
    <p
      className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-sm"
      aria-live="polite"
    >
      <mark className="font-semibold">I might be wrong</mark>{" "}
      <span>
        {label(belief.attribute)} is{" "}
        <strong className="font-mono">{belief.state}</strong>
        {event ? (
          <>
            {" "}
            since {label(event.channel)}{" "}
            <span className="font-mono">{event.id}</span> ·{" "}
            <time dateTime={event.observed_at}>
              {demoDay(event.observed_at, now ?? event.observed_at)}
            </time>
          </>
        ) : (
          flag?.reason && (
            <>
              {" "}
              · {flag.reason}
              {causeId && !flag.reason.includes(causeId) && ` · ${causeId}`}
            </>
          )
        )}
      </span>
    </p>
  );
}

export function AgentReply({
  answer,
  baseline = false,
  customer,
  now,
}: {
  answer?: TurnResult | null;
  baseline?: boolean;
  customer: string;
  now?: string | null;
}) {
  const belief = baseline ? answer?.receipt.relied_on[0] : undefined;
  const reply = answer?.reply ?? "This agent did not return an answer.";
  const doubt = baseline
    ? null
    : /\b(?:i\s+)?might\s+be\s+wrong\b/i.exec(reply);
  const uncertain =
    !baseline && !doubt && answer && answer.decision.kind !== "ACT"
      ? answer.receipt.relied_on.find(
          ({ state }) =>
            state === "STALE" || state === "UNSURE" || state === "CONTESTED",
        )
      : undefined;

  return (
    <div
      className={`space-y-2 ${baseline ? "border border-rule bg-ground p-3" : "py-1"}`}
    >
      {uncertain && (
        <DoubtBanner belief={uncertain} customer={customer} now={now} />
      )}
      <p
        aria-live="polite"
        className="font-display text-[1.375rem] leading-snug text-ink wrap-anywhere whitespace-pre-wrap"
      >
        {doubt ? (
          <>
            {reply.slice(0, doubt.index)}
            <mark>{doubt[0]}</mark>
            {reply.slice(doubt.index + doubt[0].length)}
          </>
        ) : (
          reply
        )}
      </p>
      {belief && (
        <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm tabular-nums">
          <strong className="font-display text-3xl font-medium text-muted">
            {percent(belief.p)}
          </strong>
          <span className="text-body">
            confidence · {label(belief.attribute)}
          </span>
        </p>
      )}
    </div>
  );
}
