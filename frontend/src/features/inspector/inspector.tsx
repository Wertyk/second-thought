import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowLeft, ArrowUpRight, Shield } from "lucide-react";
import { useId, useState } from "react";
import {
  ForgetDialog,
  type ForgetSelection,
} from "@/features/forget-dialog/forget-dialog";
import { MemoryExport } from "@/features/memory-export/memory-export";
import { memoryKeys, refreshMemory } from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import { label } from "@/shared/lib/format";
import { BeliefRow } from "./belief-row";
import { CorrectDialog } from "./correct-dialog";
import { inspectorQuery } from "./inspector-data";

type Schema = components["schemas"];

const categoryOrder = new Map(
  [
    "Identity",
    "Address & delivery",
    "Orders",
    "Loyalty",
    "Health & sensitive",
    "Preferences",
  ].map((category, index) => [category.toLowerCase(), index]),
);

function orderedCategories(data: Schema["InspectorResponse"]) {
  const groups = new Map(
    Object.entries(data.groups).map(([category, beliefs]) => [
      category,
      {
        beliefs: beliefs.filter(({ state }) => state !== "REVOKED"),
        forgotten: [] as Schema["RevokedMemory"][],
      },
    ]),
  );
  for (const row of data.revoked) {
    const category = row.category ?? "Forgotten memory";
    const group = groups.get(category);
    if (group) group.forgotten.push(row);
    else groups.set(category, { beliefs: [], forgotten: [row] });
  }
  return [...groups.entries()]
    .filter(([, group]) => group.beliefs.length || group.forgotten.length)
    .sort(
      ([a], [b]) =>
        (categoryOrder.get(a.toLowerCase()) ?? Infinity) -
          (categoryOrder.get(b.toLowerCase()) ?? Infinity) ||
        a.localeCompare(b),
    );
}

function ReceiptLink({ id }: { id: string }) {
  return (
    <Link
      to="/receipts/$id"
      params={{ id }}
      className="inline-flex items-center gap-1 font-medium text-teal-900 underline underline-offset-2"
    >
      View receipt {id} <ArrowUpRight size={14} aria-hidden="true" />
    </Link>
  );
}

function ForgottenRow({ row }: { row: Schema["RevokedMemory"] }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 px-4 py-3.5 text-sm sm:px-5">
      <div>
        <h3 className="font-medium">{label(row.attribute)}</h3>
        <p className="text-stone-700">
          Forgotten{" "}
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
  const hasMemory =
    categories.some(([, { beliefs }]) => beliefs.length > 0) ||
    data?.events.some(({ status }) => status === "recorded");
  const revoked = new Set(data?.revoked.map(({ attribute }) => attribute));

  return (
    <div className="space-y-5">
      <header className="space-y-3">
        <Link
          to="/c/$customer"
          params={{ customer }}
          className="inline-flex items-center gap-1.5 text-sm font-medium text-teal-900 hover:underline"
        >
          <ArrowLeft size={15} aria-hidden="true" /> Back to chat
        </Link>
        <div className="flex flex-wrap items-start gap-3">
          <Shield
            size={30}
            className="mt-1 shrink-0 text-teal-800"
            aria-hidden="true"
          />
          <div className="min-w-0">
            <h1 id={titleId}>What do you remember about me?</h1>
            {data && (
              <p className="mt-1 text-sm text-stone-700">
                {data.customer.name} · {data.customer.id}
              </p>
            )}
          </div>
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
          className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-teal-200 bg-teal-50 px-4 py-2.5 text-sm"
        >
          Memory forgotten. <ReceiptLink id={receipt} />
        </p>
      )}
      {inspector.isPending && <p role="status">Loading your memory…</p>}
      {inspector.isError && (
        <div className="space-y-2">
          <p role="alert" className="text-red-800">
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
        <p className="text-stone-700">There are no beliefs on record.</p>
      )}
      {data &&
        categories.map(([category, { beliefs, forgotten }], index) => {
          const active = new Set(
            beliefs
              .filter(({ state }) => state !== "SUPERSEDED")
              .map(({ attribute }) => attribute),
          );
          const heading = `${titleId}-category-${index}`;
          return (
            <section
              aria-labelledby={heading}
              key={category}
              className="divide-y divide-stone-200 rounded-xl border border-stone-200 bg-white"
            >
              <header className="flex flex-wrap items-center justify-between gap-2 rounded-t-xl bg-stone-100/70 px-4 py-2.5 sm:px-5">
                <h2 id={heading}>{category}</h2>
                {active.size > 0 && (
                  <button
                    type="button"
                    className="memory-destructive"
                    onClick={() =>
                      setForget({
                        name: category,
                        request: { kind: "category", target: category },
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
                    !revoked.has(attribute) &&
                    (state !== "SUPERSEDED" || !active.has(attribute)),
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
                              (attribute) => attribute !== belief.attribute,
                            )
                          : [...previous, belief.attribute],
                      )
                    }
                    onCorrect={() => setCorrect(belief)}
                    onForget={() =>
                      setForget({
                        name: label(belief.attribute),
                        request: { kind: "fact", target: belief.attribute },
                      })
                    }
                  />
                ))}
              {forgotten.map((row) => (
                <ForgottenRow key={row.attribute} row={row} />
              ))}
            </section>
          );
        })}
      {forget && (
        <ForgetDialog
          customer={customer}
          selection={forget}
          onClose={() => setForget(undefined)}
          onForgotten={async (result) => {
            client.removeQueries({ queryKey: memoryKeys.beliefs(customer) });
            await refreshMemory(client, customer);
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
