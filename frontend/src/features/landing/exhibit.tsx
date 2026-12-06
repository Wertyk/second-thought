import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowUpRight } from "lucide-react";
import { useState } from "react";
import { BeliefState } from "@/entities/belief/belief-state";
import { actionsQuery, inspectorQuery } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";
import { demoDateTime, label, percent, valueLabel } from "@/shared/lib/format";
import { actionAppearance } from "@/shared/lib/state-styles";
import { StatusPill } from "@/shared/ui/status-pill";

type Meta = components["schemas"]["MetaResponse"];

export const exhibitCustomerId = "C-1001";

export function Exhibit({
  customer,
  suggestion,
  now,
}: {
  customer: Meta["customers"][number];
  suggestion?: NonNullable<Meta["suggestions"]>[number];
  now: string;
}) {
  const [typical, setTypical] = useState(false);
  const memory = useQuery(inspectorQuery(customer.id));
  const actions = useQuery(actionsQuery(customer.id, "second_thought"));
  const beliefs = Object.values(memory.data?.groups ?? {}).flat();
  const address =
    beliefs.find(
      ({ attribute, state }) =>
        attribute === "delivery_address" && state === "STALE",
    ) ??
    beliefs.find(
      ({ attribute, state }) =>
        attribute === "delivery_address" &&
        state !== "SUPERSEDED" &&
        state !== "REVOKED",
    );
  const stale = [
    ...new Set(
      beliefs
        .filter(({ state }) => state === "STALE")
        .map(({ attribute }) => attribute),
    ),
  ];
  const delivery = actions.data?.find(
    ({ kind, state }) =>
      (kind === "schedule_delivery" || kind === "delivery.recurring_friday") &&
      state === "PAUSED",
  );
  const causeId =
    address?.flags.find(
      ({ code, event_id }) => code === "invalidation" && event_id,
    )?.event_id ?? delivery?.cause_event_id;
  const cause = memory.data?.events.find(
    (event) => event.id === causeId && event.status === "recorded",
  );
  const needsConfirmation = address?.state === "STALE" && Boolean(delivery);

  return (
    <article aria-label="Exhibit A" className="exhibit">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-ink bg-panel px-4 py-3 sm:px-5">
        <span className="eyebrow text-ink">Exhibit A</span>
        <span className="eyebrow">
          {customer.id} · {customer.name}
          {suggestion && ` · ${label(suggestion.channel)}`}
        </span>
      </header>
      <div className="space-y-4 p-4 sm:p-5">
        {suggestion && (
          <blockquote className="case-panel p-3 text-sm">
            {suggestion.text}
          </blockquote>
        )}
        <fieldset className="flex min-w-0 flex-wrap gap-2">
          <legend className="sr-only">Choose agent</legend>
          <button
            type="button"
            className={typical ? "primary-control" : "chat-control"}
            aria-pressed={typical}
            onClick={() => setTypical(true)}
          >
            Typical agent memory
          </button>
          <button
            type="button"
            className={typical ? "chat-control" : "primary-control"}
            aria-pressed={!typical}
            onClick={() => setTypical(false)}
          >
            Second Thought
          </button>
        </fieldset>
        {typical ? (
          <p className="border-t border-dashed border-rule-strong pt-3 font-display text-2xl leading-tight text-ink">
            Typical memory can reuse the last saved address and send the order
            before checking whether the customer moved.
          </p>
        ) : (
          <>
            {needsConfirmation && (
              <blockquote className="font-display text-2xl leading-tight text-ink">
                <mark>I might be wrong</mark> about your address. Where should
                your usual order go?
              </blockquote>
            )}
            {(memory.isPending || actions.isPending) && (
              <p role="status">Loading case evidence…</p>
            )}
            {(memory.error || actions.error) && (
              <p role="status" className="text-sm text-doubt">
                Some case evidence is unavailable.
              </p>
            )}
            <dl className="grid gap-3 border-t border-dashed border-rule-strong pt-3 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
              {address && (
                <>
                  <dt className="eyebrow">Delivery address</dt>
                  <dd className="flex flex-wrap items-center gap-2 wrap-anywhere">
                    <BeliefState state={address.state} />
                    <span>{valueLabel(address.value, address.attribute)}</span>
                    <span className="font-mono">P {percent(address.p)}</span>
                  </dd>
                </>
              )}
              {cause && (
                <>
                  <dt className="eyebrow">Evidence that changed it</dt>
                  <dd>
                    {label(cause.channel)}{" "}
                    <span className="font-mono">{cause.id}</span> ·{" "}
                    {demoDateTime(cause.observed_at, now)}
                  </dd>
                </>
              )}
              {memory.data && (
                <>
                  <dt className="eyebrow">Stale beliefs</dt>
                  <dd>
                    <span className="font-mono">{stale.length}</span>{" "}
                    {stale.length === 1 ? "stale belief" : "stale beliefs"}
                    {stale.length > 0 && ` · ${stale.map(label).join(", ")}`}
                  </dd>
                </>
              )}
              {delivery && (
                <>
                  <dt className="eyebrow">Action</dt>
                  <dd className="flex flex-wrap items-center gap-2">
                    <StatusPill appearance={actionAppearance[delivery.state]}>
                      {delivery.state}
                    </StatusPill>
                    <span className="font-mono">{delivery.id}</span>
                    {delivery.scheduled_at &&
                      demoDateTime(delivery.scheduled_at, now)}
                  </dd>
                </>
              )}
            </dl>
            {needsConfirmation && (
              <p className="border-t border-dashed border-rule-strong pt-3 text-sm">
                <strong className="text-ink">What would change my mind</strong>
                {" · "}Confirm the current delivery address.
              </p>
            )}
          </>
        )}
      </div>
      <footer className="border-t border-ink bg-panel px-4 sm:px-5">
        <Link
          className="case-link"
          to="/c/$customer"
          params={{ customer: customer.id }}
        >
          Compare replies and receipts{" "}
          <ArrowUpRight aria-hidden="true" size={15} />
        </Link>
      </footer>
    </article>
  );
}
