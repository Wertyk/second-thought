import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowUpRight, Layers2, ScanLine } from "lucide-react";
import { ActionsPanel } from "@/features/actions-panel/actions-panel";
import { AgentReply } from "@/features/chat/agent-reply";
import { scopePrompt, useChat, whySearch } from "@/features/chat/chat-data";
import { Composer } from "@/features/chat/composer";
import { LoyaltyEvidence } from "@/features/chat/loyalty-evidence";
import { BlastRadius } from "@/features/forget-dialog/forget-dialog";
import { ReceiptCard } from "@/features/receipt-card/receipt-card";
import { useTour } from "@/features/tour/tour-context";
import { receiptQuery } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";
import { label } from "@/shared/lib/format";
import { Disclosure } from "@/shared/ui/disclosure";

type TurnResult = components["schemas"]["TurnResult"];

export const Route = createFileRoute("/c/$customer")({ component: ChatRoute });

function ChatRoute() {
  const { customer } = Route.useParams();
  return <Chat key={customer} customer={customer} />;
}

function TurnReceipt({
  answer,
  customer,
  now,
  guided,
  presenter,
}: {
  answer: TurnResult;
  customer: string;
  now: string | null;
  guided?: boolean;
  presenter?: boolean;
}) {
  const receipt = useQuery({
    ...receiptQuery(customer, answer.receipt.id),
    initialData: answer.receipt,
    staleTime: Infinity,
  });
  if (receipt.error)
    return (
      <p role="alert" className="text-sm text-doubt">
        {receipt.error.message}
      </p>
    );
  if (receipt.data.type !== "reliance") return null;

  return (
    <ReceiptCard
      receipt={receipt.data}
      now={now}
      presenter={presenter}
      why={
        <Link
          to="/graph/$customer"
          params={{ customer }}
          search={{ ...whySearch(answer), ...(guided && { tour: 1, beat: 1 }) }}
          data-tour-highlight={guided}
          className="chat-control"
        >
          Why? <ArrowUpRight aria-hidden="true" size={14} />
        </Link>
      }
    />
  );
}

function Chat({ customer }: { customer: string }) {
  const tour = useTour();
  const step = tour?.subject === customer ? tour?.search.tour : undefined;
  const verifyStep = step === 2 && !tour?.search.beat;
  const presenter = Boolean(tour?.search.autoplay && step);
  const showLoyaltyFirst = presenter && step === 2;
  const {
    meta,
    knownCustomer,
    turns,
    latest,
    baselineActions,
    secondThoughtActions,
    loyalty,
    usedLoyalty,
    command,
    forget,
    cancelForget,
  } = useChat(customer);
  const name = meta.data?.customers.find(({ id }) => id === customer)?.name;
  const suggestions = (meta.data?.suggestions ?? []).filter(
    ({ subject }) => subject === customer,
  );
  const olderTurns = turns.slice(0, -1).reverse();
  const baseline = latest?.answers.baseline;
  const thought = latest?.answers.second_thought;
  const preview = step !== 3 ? thought?.forget_preview : undefined;
  const pending = command.isPending || forget.isPending || Boolean(tour?.busy);
  const pausedDelivery =
    presenter && step === 1
      ? secondThoughtActions.data?.find(
          ({ state, uses }) =>
            state === "PAUSED" && uses.includes("delivery_address"),
        )
      : undefined;
  const loyaltyEvidence = usedLoyalty && (
    <LoyaltyEvidence
      candidates={loyalty.data ?? []}
      now={meta.data?.now ?? null}
      pending={pending || loyalty.isFetching}
      loading={loyalty.isPending}
      error={loyalty.error?.message}
      guided={verifyStep && !tour?.search.autoplay}
      presenter={presenter}
      verify={
        verifyStep && tour ? tour.act : () => command.mutate({ kind: "verify" })
      }
      echo={(source) => command.mutate({ kind: "echo", ...source })}
    />
  );

  return (
    <div className="space-y-2">
      {!knownCustomer && <h1>{customer}</h1>}
      {meta.isPending && <p role="status">Loading demo metadata…</p>}
      {meta.error && (
        <p role="alert" className="text-doubt">
          {meta.error.message}
        </p>
      )}
      {meta.data && !knownCustomer && (
        <p role="alert">This customer is unavailable in the demo.</p>
      )}
      {knownCustomer && (
        <Composer
          customerName={name ?? customer}
          customerId={customer}
          customerNavigation={
            <nav
              aria-label="Customer file"
              className="flex flex-wrap gap-x-4 gap-y-1"
            >
              <Link
                to="/me/$customer"
                params={{ customer }}
                className="case-link"
              >
                Memory inspector
              </Link>
              <Link
                to="/graph/$customer"
                params={{ customer }}
                search={{ beliefs: [], receipt: undefined }}
                className="case-link"
              >
                Justification graph
              </Link>
              <Link
                to="/log/$customer"
                params={{ customer }}
                className="case-link"
              >
                Event ledger
              </Link>
            </nav>
          }
          suggestions={suggestions}
          pending={pending}
          scopePrompt={scopePrompt(latest)}
          send={async (text, channel, refs) => {
            await command.mutateAsync({ kind: "turn", text, channel, refs });
          }}
        />
      )}
      <div aria-live="polite" className="space-y-2 empty:hidden">
        {command.data && (
          <p role="status" className="text-sm text-verified">
            {command.data}
          </p>
        )}
      </div>
      {command.error && (
        <p
          role="alert"
          className="border border-doubt bg-highlighter px-3 py-2 text-sm text-ink"
        >
          {command.error.message}
        </p>
      )}
      {forget.data && !forget.isPending && (
        <p role="status" className="text-sm text-verified">
          The request was completed.{" "}
          <Link
            to="/receipts/$id"
            params={{ id: forget.data.id }}
            className="case-link"
          >
            View signed forget receipt
          </Link>
        </p>
      )}
      {latest && (
        <div className="case-panel flex items-start gap-3 px-3 py-2 text-sm">
          <span className="eyebrow shrink-0">You</span>
          <p className="wrap-break-word whitespace-pre-wrap">
            {latest.message}
          </p>
        </div>
      )}
      {knownCustomer && (
        <div className="grid items-start gap-4 md:grid-cols-2 lg:grid-cols-[minmax(0,0.68fr)_minmax(0,1fr)] lg:gap-6">
          <section
            aria-labelledby="typical-agent-title"
            className="case-panel space-y-3 p-3 sm:p-4"
          >
            <h2
              id="typical-agent-title"
              className="flex items-center gap-2 border-b border-rule-strong pb-2 font-sans text-sm font-semibold text-muted"
            >
              <Layers2 aria-hidden="true" size={18} className="text-muted" />{" "}
              Typical agent memory
            </h2>
            {latest ? (
              <AgentReply answer={baseline} baseline customer={customer} />
            ) : (
              <p className="text-sm text-body">
                Send a message to compare answers.
              </p>
            )}
            <ActionsPanel
              actions={baselineActions.data ?? []}
              focusKind={baseline?.decision.action}
              pending={baselineActions.isPending}
              error={baselineActions.error?.message}
            />
          </section>
          <section
            aria-labelledby="second-thought-title"
            className="exhibit space-y-3 p-3 sm:p-4"
          >
            <h2
              id="second-thought-title"
              className="flex items-center gap-2 border-b border-ink pb-2 font-sans text-sm font-semibold"
            >
              <ScanLine
                aria-hidden="true"
                size={18}
                className="text-verified"
              />{" "}
              Second Thought
            </h2>
            {latest && (
              <div data-presenter-focus="chat-reply">
                <AgentReply
                  answer={thought}
                  customer={customer}
                  now={latest.now}
                />
              </div>
            )}
            {step === 3 && tour?.forgetPreview && (
              <div
                className="border border-rule bg-ground p-3"
                data-presenter-focus="forget-preview"
              >
                <BlastRadius preview={tour.forgetPreview} />
              </div>
            )}
            {preview && (
              <section
                aria-label="Review forget request"
                className="case-panel space-y-3 p-3"
              >
                <p className="text-sm font-medium">
                  {preview.request.target
                    ? `Forget ${label(preview.request.target).toLowerCase()}`
                    : `Forget all memory for ${name ?? customer}`}
                </p>
                <BlastRadius preview={preview} />
                {preview.request.restrict_purpose && (
                  <p className="text-sm">
                    Restrict{" "}
                    {label(preview.request.restrict_purpose).toLowerCase()} for{" "}
                    {label(
                      preview.request.restrict_target ??
                        preview.request.target ??
                        customer,
                    ).toLowerCase()}
                    .
                  </p>
                )}
                {forget.error && <p role="alert">{forget.error.message}</p>}
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className="chat-control"
                    disabled={pending}
                    onClick={cancelForget}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="memory-destructive"
                    disabled={pending}
                    onClick={() => forget.mutate(preview.request)}
                  >
                    {forget.isPending ? "Forgetting…" : "Confirm forgetting"}
                  </button>
                </div>
              </section>
            )}
            {showLoyaltyFirst && loyaltyEvidence}
            <div
              className={
                latest && thought
                  ? "grid items-start gap-3 xl:grid-cols-[minmax(0,2fr)_minmax(0,1.05fr)]"
                  : undefined
              }
            >
              {latest && thought && (
                <TurnReceipt
                  answer={thought}
                  customer={customer}
                  now={latest.now}
                  presenter={presenter}
                  guided={
                    step === 1 && !tour?.search.beat && !tour?.search.autoplay
                  }
                />
              )}
              <ActionsPanel
                actions={secondThoughtActions.data ?? []}
                focusKind={thought?.decision.action}
                focusId={pausedDelivery?.id}
                presenterFocus={presenter}
                pending={secondThoughtActions.isPending}
                error={secondThoughtActions.error?.message}
              />
            </div>
            {!showLoyaltyFirst && loyaltyEvidence}
          </section>
        </div>
      )}
      {olderTurns.length > 0 && (
        <section
          aria-label="Earlier turns"
          className="space-y-2 border-t border-rule pt-4"
        >
          <h2>Earlier turns</h2>
          {olderTurns.map((turn, index) => (
            <Disclosure
              key={`${turn.answers.second_thought?.receipt.id ?? "turn"}:${index}`}
              label={turn.message}
            >
              <div className="grid items-start gap-4 md:grid-cols-2">
                <div className="min-w-0 space-y-2">
                  <h3 className="font-semibold">Typical agent memory</h3>
                  <AgentReply
                    baseline
                    answer={turn.answers.baseline}
                    customer={customer}
                  />
                </div>
                <div className="min-w-0 space-y-2">
                  <h3 className="font-semibold">Second Thought</h3>
                  <AgentReply
                    answer={turn.answers.second_thought}
                    customer={customer}
                    now={turn.now}
                  />
                  {turn.answers.second_thought && (
                    <TurnReceipt
                      answer={turn.answers.second_thought}
                      customer={customer}
                      now={turn.now}
                    />
                  )}
                </div>
              </div>
            </Disclosure>
          ))}
        </section>
      )}
    </div>
  );
}
