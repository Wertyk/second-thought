import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowLeft, ArrowUpRight } from "lucide-react";
import { useId, useState } from "react";
import { BeliefState } from "@/entities/belief/belief-state";
import {
  ForgetDialog,
  type ForgetSelection,
} from "@/features/forget-dialog/forget-dialog";
import { MemoryExport } from "@/features/memory-export/memory-export";
import {
  inspectorQuery,
  purgeForgottenMemory,
} from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import { label } from "@/shared/lib/format";
import { BeliefRow } from "./belief-row";
import { CorrectDialog } from "./correct-dialog";

type Schema = components["schemas"];

const sections = [
  ["identity", "Identity"],
  ["location", "Address & delivery"],
  ["orders", "Orders"],
  ["loyalty", "Loyalty"],
  ["health", "Health & sensitive"],
  ["preferences", "Preferences"],
  ["payments", "Payments"],
  ["policy", "Policies"],
  ["privacy", "Privacy"],
] as const;

function orderedCategories(data: Schema["InspectorResponse"]) {
  const groups = new Map<
    string,
    {
      title: string;
      order: number;
      beliefs: Schema["Belief"][];
      forgotten: Schema["RevokedMemory"][];
    }
  >();
  function groupFor(category: string) {
    const root = category.split(".", 1)[0] ?? category;
    const order = sections.findIndex(
      ([selector, title]) => selector === root || title === category,
    );
    const section = sections[order];
    const selector = section?.[0] === root ? root : category;
    const existing = groups.get(selector);
    if (existing) return existing;
    const group = {
      title: section?.[1] ?? label(category),
      order: order < 0 ? sections.length : order,
      beliefs: [],
      forgotten: [],
    };
    groups.set(selector, group);
    return group;
  }
  for (const [category, beliefs] of Object.entries(data.groups)) {
    groupFor(category).beliefs.push(
      ...beliefs.filter(({ state }) => state !== "REVOKED"),
    );
  }
  for (const row of data.revoked) {
    groupFor(
      row.category === "*" || !row.category ? "Forgotten memory" : row.category,
    ).forgotten.push(row);
  }
  return [...groups.entries()]
    .filter(([, group]) => group.beliefs.length || group.forgotten.length)
    .sort(
      ([, a], [, b]) => a.order - b.order || a.title.localeCompare(b.title),
    );
}

function ReceiptLink({ id }: { id: string }) {
  return (
    <Link to="/receipts/$id" params={{ id }} className="case-link">
      View receipt {id} <ArrowUpRight size={14} aria-hidden="true" />
    </Link>
  );
}

function ForgottenRow({ row }: { row: Schema["RevokedMemory"] }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 px-4 py-3.5 text-sm sm:px-5">
      <div>
        <h3 className="font-medium">{label(row.attribute)}</h3>
        <p className="flex flex-wrap items-center gap-2 text-muted">
          <span className="redaction">Erased</span> Forgotten{" "}
          <time dateTime={row.forgotten_at}>
            {row.forgotten_at.slice(0, 10)}
          </time>
        </p>
      </div>
      <ReceiptLink id={row.receipt_id} />
    </div>
  );
}

export function Inspector({
  customer,
  tourRestrict,
}: {
  customer: string;
  tourRestrict?: "guided" | "presenter";
}) {
  const client = useQueryClient();
  const inspector = useQuery(inspectorQuery(customer));
  const meta = useQuery(metaQuery);
  const titleId = useId();
  const [forget, setForget] = useState<ForgetSelection>();
  const [correct, setCorrect] = useState<Schema["Belief"]>();
  const [visibleHistory, setVisibleHistory] = useState<string[]>([]);
  const [receipt, setReceipt] = useState<string>();
  const data = inspector.isError ? undefined : inspector.data;
  const categories = data ? orderedCategories(data) : [];
  const presenter = tourRestrict === "presenter";
  const hasMemory =
    categories.some(([, { beliefs }]) => beliefs.length > 0) ||
    data?.events.some(({ status }) => status === "recorded");

  return (
    <div className="space-y-5">
      <header
        className={
          presenter
            ? "grid items-end gap-x-4 gap-y-1 lg:grid-cols-[minmax(0,1fr)_auto]"
            : "space-y-3"
        }
        data-presenter-focus="inspector-header"
      >
        <Link
          to="/c/$customer"
          params={{ customer }}
          className={presenter ? "case-link lg:col-span-2" : "case-link"}
        >
          <ArrowLeft size={15} aria-hidden="true" /> Back to chat
        </Link>
        <div className="space-y-2">
          {data && (
            <p className="eyebrow">
              {data.customer.id} · {data.customer.name} · Synthetic
            </p>
          )}
          <h1 id={titleId} className={presenter ? "text-4xl" : undefined}>
            What do you remember about me?
          </h1>
          <p>Inspect each belief, its sources and the purposes it can serve.</p>
        </div>
        {data && (
          <div className="flex flex-wrap gap-2">
            <MemoryExport customer={customer} />
            <button
              type="button"
              className="memory-destructive"
              disabled={!hasMemory}
              onClick={() =>
                setForget({ name: "everything", request: { kind: "subject" } })
              }
            >
              Forget everything about me
            </button>
          </div>
        )}
      </header>

      {receipt && (
        <p
          role="status"
          className="flex flex-wrap items-center gap-x-3 gap-y-1 border border-verified-tint bg-verified-tint px-4 py-2.5 text-sm"
        >
          Memory forgotten. <ReceiptLink id={receipt} />
        </p>
      )}
      {inspector.isPending && <p role="status">Loading your memory…</p>}
      {inspector.isError && (
        <div className="space-y-2">
          <p role="alert" className="text-doubt">
            {inspector.error.message}
          </p>
          <button
            type="button"
            className="chat-control"
            onClick={() => void inspector.refetch()}
          >
            Retry
          </button>
        </div>
      )}
      {data && categories.length === 0 && (
        <p className="text-body">There are no beliefs on record.</p>
      )}
      {data && (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,18rem)]">
          <div
            className={
              presenter
                ? "grid min-w-0 items-start gap-3 lg:grid-cols-2"
                : "min-w-0 space-y-4"
            }
          >
            {categories.map(
              ([selector, { title, beliefs, forgotten }], index) => {
                const active = new Set(
                  beliefs
                    .filter(({ state }) => state !== "SUPERSEDED")
                    .map(({ attribute }) => attribute),
                );
                const heading = `${titleId}-category-${index}`;
                return (
                  <section
                    aria-labelledby={heading}
                    key={selector}
                    className="divide-y divide-rule border border-rule-strong bg-ground"
                  >
                    <header
                      className="flex flex-wrap items-center justify-between gap-2 bg-panel px-4 py-2.5 sm:px-5"
                      data-presenter-focus={
                        index < 2 ? "inspector-section" : undefined
                      }
                    >
                      <h2 id={heading}>{title}</h2>
                      {active.size > 0 && (
                        <button
                          type="button"
                          className="memory-destructive"
                          onClick={() =>
                            setForget({
                              name: title,
                              request: { kind: "category", target: selector },
                            })
                          }
                        >
                          Forget category
                        </button>
                      )}
                    </header>
                    {beliefs
                      .filter(
                        ({ state, attribute }) =>
                          state !== "SUPERSEDED" || !active.has(attribute),
                      )
                      .map((belief) => (
                        <BeliefRow
                          key={belief.id}
                          belief={belief}
                          now={meta.data?.now}
                          restrictions={data.restrictions}
                          tourRestrict={
                            belief.attribute === "delivery_address"
                              ? tourRestrict
                              : undefined
                          }
                          history={visibleHistory.includes(belief.attribute)}
                          onHistory={() =>
                            setVisibleHistory((previous) =>
                              previous.includes(belief.attribute)
                                ? previous.filter(
                                    (attribute) =>
                                      attribute !== belief.attribute,
                                  )
                                : [...previous, belief.attribute],
                            )
                          }
                          onCorrect={() => setCorrect(belief)}
                          onForget={() =>
                            setForget({
                              name: label(belief.attribute),
                              request: {
                                kind: "fact",
                                target: belief.attribute,
                              },
                            })
                          }
                        />
                      ))}
                    {forgotten.map((row) => (
                      <ForgottenRow
                        key={`${row.receipt_id}:${row.attribute}`}
                        row={row}
                      />
                    ))}
                  </section>
                );
              },
            )}
          </div>
          <aside
            className="min-w-0 space-y-3"
            data-presenter-focus="inspector-sidebar"
          >
            <section className="case-panel space-y-3 p-4">
              <h2 className="text-2xl">How we may use your data</h2>
              <p className="text-sm text-body">
                Open Restrict on a belief to change which purposes can use it.
              </p>
              {data.restrictions.length > 0 && (
                <ul
                  aria-label="Current restrictions"
                  className="divide-y divide-dashed divide-rule-strong text-sm"
                >
                  {data.restrictions.map(({ id, attribute, purpose }) => (
                    <li key={id} className="py-2 wrap-anywhere">
                      {label(attribute)} · {label(purpose)}
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section className="case-panel space-y-2 p-3">
              <h2 className="text-xl">Reading the states</h2>
              <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-2 gap-y-1 text-xs leading-4">
                {(
                  [
                    ["KNOWN", "Strong evidence"],
                    ["LIKELY", "Credible, some doubt"],
                    ["UNSURE", "Too little evidence"],
                    ["CONTESTED", "Sources disagree"],
                    ["STALE", "Evidence needs review"],
                  ] as const
                ).map(([state, description]) => (
                  <div key={state} className="contents">
                    <dt>
                      <BeliefState state={state} />
                    </dt>
                    <dd>{description}</dd>
                  </div>
                ))}
              </dl>
            </section>
          </aside>
        </div>
      )}
      {forget && (
        <ForgetDialog
          customer={customer}
          selection={forget}
          onClose={() => setForget(undefined)}
          onForgotten={async (result) => {
            setCorrect(undefined);
            setVisibleHistory([]);
            await purgeForgottenMemory(client, customer);
            setReceipt(result.id);
            setForget(undefined);
          }}
        />
      )}
      {correct && (
        <CorrectDialog
          customer={customer}
          belief={correct}
          onClose={() => setCorrect(undefined)}
          onCorrected={() => {
            setVisibleHistory((previous) => [
              ...new Set([...previous, correct.attribute]),
            ]);
            setCorrect(undefined);
          }}
        />
      )}
    </div>
  );
}
