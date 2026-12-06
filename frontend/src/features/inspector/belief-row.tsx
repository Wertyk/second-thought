import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { BeliefState } from "@/entities/belief/belief-state";
import { OpinionBar } from "@/entities/belief/opinion-bar";
import {
  appliesTo,
  RestrictToggles,
} from "@/features/restrict-toggles/restrict-toggles";
import { beliefQuery } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";
import { ageLabel, label, valueLabel } from "@/shared/lib/format";
import { useFeedback } from "./inspector-data";

type Schema = components["schemas"];
type Belief = Schema["Belief"];

function History({
  customer,
  attribute,
}: {
  customer: string;
  attribute: string;
}) {
  const history = useQuery(beliefQuery(customer, attribute));
  const previous = history.data?.candidates.filter(
    ({ state }) => state === "SUPERSEDED",
  );
  if (history.isPending)
    return (
      <p role="status" className="text-sm">
        Loading previous values…
      </p>
    );
  if (history.error)
    return (
      <p role="alert" className="text-sm text-red-800">
        {history.error.message}
      </p>
    );
  if (!previous?.length)
    return <p className="text-sm text-stone-700">No previous values.</p>;
  return (
    <ul className="space-y-2" aria-label="Previous values">
      {previous.map((belief) => (
        <li
          key={belief.id}
          className="flex flex-wrap items-center gap-2 text-sm text-stone-700"
        >
          <s className="wrap-anywhere">
            {valueLabel(belief.value, belief.attribute)}
          </s>
          <BeliefState state={belief.state} />
        </li>
      ))}
    </ul>
  );
}

export function BeliefRow({
  belief,
  now,
  restrictions,
  tourRestrict,
  history,
  onHistory,
  onCorrect,
  onForget,
}: {
  belief: Belief;
  now?: string;
  restrictions: Schema["Restriction"][];
  tourRestrict?: "guided" | "presenter";
  history: boolean;
  onHistory: () => void;
  onCorrect: () => void;
  onForget: () => void;
}) {
  const togglesId = useId();
  const headingId = useId();
  const [restrict, setRestrict] = useState(tourRestrict === "presenter");
  const row = useRef<HTMLElement>(null);
  useEffect(() => {
    if (tourRestrict === "presenter")
      row.current?.scrollIntoView({ block: "start" });
  }, [tourRestrict]);
  const feedback = useFeedback(belief.subject);
  const matching = restrictions.filter((row) => appliesTo(row, belief));
  const latest = belief.roots.reduce<string | null>(
    (date, root) =>
      !date || Date.parse(root.observed_at) > Date.parse(date)
        ? root.observed_at
        : date,
    null,
  );
  const age = latest && now ? ageLabel(latest, now) : null;

  return (
    <article
      ref={row}
      aria-labelledby={headingId}
      className="space-y-3 px-4 py-3.5 sm:px-5"
    >
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] sm:gap-6">
        <div className="min-w-0 space-y-1.5">
          <h3 id={headingId} className="text-sm font-medium text-stone-700">
            {label(belief.attribute)}
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            {belief.state === "SUPERSEDED" ? (
              <s className="font-semibold wrap-anywhere">
                {valueLabel(belief.value, belief.attribute)}
              </s>
            ) : (
              <p className="font-semibold wrap-anywhere">
                {valueLabel(belief.value, belief.attribute)}
              </p>
            )}
            <BeliefState state={belief.state} />
          </div>
          <p className="text-xs text-stone-700">
            from {belief.mentions}{" "}
            {belief.mentions === 1 ? "source" : "sources"} (
            {belief.independent_roots} independent)
            {" · Last seen "}
            {latest ? (
              <time dateTime={latest} title={latest}>
                {age ?? latest.slice(0, 10)}
              </time>
            ) : (
              "unavailable"
            )}
          </p>
        </div>
        <div className="min-w-0 space-y-2">
          <OpinionBar b={belief.b} u={belief.u} d={belief.d} p={belief.p} />
          {belief.purposes.length ? (
            <ul aria-label="Allowed purposes" className="flex flex-wrap gap-1">
              {belief.purposes.map((purpose) => (
                <li
                  key={purpose}
                  className="rounded border border-stone-200 bg-stone-50 px-1.5 py-0.5 text-xs text-stone-800"
                >
                  {label(purpose)}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-stone-700">No allowed purposes</p>
          )}
        </div>
      </div>
      {belief.state !== "SUPERSEDED" && (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="chat-control"
            disabled={feedback.isPending}
            onClick={() =>
              feedback.mutate({
                kind: "confirm",
                attribute: belief.attribute,
                value: belief.value,
              })
            }
          >
            {feedback.isPending ? "Confirming…" : "Confirm"}
          </button>
          <button
            type="button"
            className="chat-control"
            disabled={feedback.isPending}
            onClick={onCorrect}
          >
            Correct
          </button>
          <button
            type="button"
            className="chat-control"
            aria-expanded={restrict}
            aria-controls={restrict ? togglesId : undefined}
            data-tour-highlight={tourRestrict === "guided"}
            onClick={() => setRestrict(!restrict)}
          >
            Restrict{matching.length > 0 && ` (${matching.length})`}
          </button>
          <button
            type="button"
            className="memory-destructive"
            onClick={onForget}
          >
            Forget
          </button>
          <button
            type="button"
            className="px-1 text-sm text-teal-900 underline underline-offset-2"
            aria-expanded={history}
            onClick={onHistory}
          >
            Previous values
          </button>
        </div>
      )}
      {feedback.isSuccess && (
        <p role="status" className="text-sm text-teal-900">
          Confirmed.
        </p>
      )}
      {feedback.error && (
        <p role="alert" className="text-sm text-red-800">
          {feedback.error.message}
        </p>
      )}
      {restrict && (
        <div id={togglesId}>
          <RestrictToggles
            customer={belief.subject}
            attribute={belief.attribute}
            purposes={belief.purposes}
            restrictions={matching}
          />
        </div>
      )}
      {history && belief.state !== "SUPERSEDED" && (
        <History customer={belief.subject} attribute={belief.attribute} />
      )}
    </article>
  );
}
