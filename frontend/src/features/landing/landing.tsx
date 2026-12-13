import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowRight, RotateCcw } from "lucide-react";
import { useTour } from "@/features/tour/tour-context";
import { clearTour } from "@/features/tour/tour-state";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import { demoClock, usd } from "@/shared/lib/format";
import { EvidenceStrip } from "./evidence-strip";
import { Exhibit, exhibitCustomerId } from "./exhibit";

const moments = [
  {
    step: 2,
    topic: "Echo",
    title: "Repetition is not evidence.",
    description:
      "Follow a loyalty claim through the records that repeat it, back to its original source.",
    link: "Loyalty echo",
  },
  {
    step: 1,
    topic: "Cascade",
    title: "One fact has a blast radius.",
    description:
      "See how a move puts old address evidence in doubt and pauses a dependent delivery.",
    link: "Paused delivery",
  },
  {
    step: 3,
    topic: "Forget",
    title: "Forgetting you can check.",
    description:
      "Follow the erasure through the ledger, then verify the signed receipt and inspect the leak probes.",
    link: "Signed forgetting",
  },
] as const;

function ModelStatus({
  mode,
  miss,
}: {
  mode: components["schemas"]["MetaResponse"]["llm_mode"];
  miss: components["schemas"]["MetaResponse"]["replay_miss"];
}) {
  if (mode === "offline")
    return <span>Deterministic rules (no live model spend)</span>;
  if (mode !== "replay") return null;

  const policy = {
    live: "Replay misses can call the live model.",
    offline: "Replay misses use deterministic rules.",
    error: "Replay misses return an error.",
  };
  return (
    <>
      <span>
        {miss === "offline" || miss === "error"
          ? "Recorded responses (no live model spend)"
          : "Recorded responses"}
      </span>
      {miss && <span>{policy[miss]}</span>}
    </>
  );
}

export function Landing() {
  const { data, error, isPending } = useQuery(metaQuery);
  const tour = useTour();

  const customer = data?.customers.find(({ id }) => id === exhibitCustomerId);
  const suggestion = data?.suggestions?.find(
    ({ id, subject }) => id === "T1" && subject === customer?.id,
  );

  return (
    <div className="space-y-10 sm:space-y-14">
      <section
        aria-labelledby="pitch"
        className="grid items-start gap-8 pt-3 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1fr)] lg:gap-12 lg:pt-8"
      >
        <div className="space-y-5 lg:pt-4">
          <p className="eyebrow">Case file · agent memory</p>
          <h1
            id="pitch"
            className="max-w-[13ch] text-[clamp(2.9rem,6.2vw,6.2rem)]"
          >
            Memory that knows it <mark>might be wrong</mark>
          </h1>
          <p className="max-w-lg text-base leading-relaxed sm:text-lg">
            Second Thought traces what an agent remembers back to the evidence.
            It pauses risky actions when facts change and proves what it
            forgets.
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              className="primary-control"
              disabled={tour?.busy || !data}
              onClick={() => tour?.start()}
            >
              Start the 2-minute tour{" "}
              <ArrowRight aria-hidden="true" size={17} />
            </button>
            {customer && (
              <Link
                className="case-link"
                to="/me/$customer"
                params={{ customer: customer.id }}
              >
                What do you remember about me?
              </Link>
            )}
          </div>
          <p className="text-sm text-muted">
            Tamra Market and its customers are synthetic.
          </p>
        </div>
        {customer && data && (
          <Exhibit customer={customer} suggestion={suggestion} now={data.now} />
        )}
      </section>

      {isPending && <p role="status">Loading demo metadata…</p>}
      {error && (
        <p role="alert" className="text-sm text-doubt">
          {error.message}
        </p>
      )}
      {tour?.busy && (
        <p role="status" className="text-sm text-body">
          Resetting the demo…
        </p>
      )}
      {tour?.error && !tour.search.tour && !tour.search.autoplay && (
        <p role="alert" className="text-sm text-doubt">
          {tour.error}
        </p>
      )}
      {data && (
        <section
          aria-label="Demo session"
          className="case-panel flex flex-wrap items-center justify-between gap-3 px-4 py-3"
        >
          <dl className="flex flex-wrap items-baseline gap-x-6 gap-y-1 text-sm">
            <div className="flex gap-1">
              <dt className="text-muted">{"Demo time: "}</dt>
              <dd>
                <time
                  className="font-mono font-medium tabular-nums"
                  dateTime={data.now}
                >
                  {demoClock(data.now)}
                </time>
              </dd>
            </div>
            <div className="flex items-baseline gap-1.5">
              <dt className="text-muted">Mode:</dt>
              <dd className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="border border-verified-tint bg-verified-tint px-1.5 font-medium text-verified">
                  {data.llm_mode}
                </span>
                {data.is_judge ? (
                  <span>
                    Scripted turns replay. Free text uses the live model without
                    a spending cap.
                  </span>
                ) : (
                  <ModelStatus mode={data.llm_mode} miss={data.replay_miss} />
                )}
              </dd>
            </div>
            {!data.judge_sign_in_available &&
              (data.llm_mode === "live" ||
                (data.llm_mode === "replay" &&
                  data.replay_miss === "live")) && (
                <div className="flex gap-1">
                  <dt className="text-muted">Daily budget remaining:</dt>
                  <dd className="font-mono font-medium tabular-nums">
                    {usd(data.daily_budget_remaining_usd)}
                  </dd>
                </div>
              )}
          </dl>
          <button
            type="button"
            className="chat-control"
            disabled={tour?.busy}
            onClick={tour?.reset}
          >
            <RotateCcw aria-hidden="true" size={14} /> Reset demo
          </button>
        </section>
      )}

      <section
        aria-labelledby="moments"
        className="space-y-4 border-t border-ink pt-6"
      >
        <h2 id="moments">Three things typical memory gets wrong</h2>
        <ul className="grid gap-3 md:grid-cols-3">
          {moments.map(({ step, topic, title, description, link }) => (
            <li
              key={step}
              className="case-panel flex h-full flex-col items-start gap-3 p-5"
            >
              <p className="eyebrow">{topic}</p>
              <h3 className="text-3xl">{title}</h3>
              <p className="flex-1 text-sm leading-relaxed">{description}</p>
              <Link
                to="/"
                search={{ ...clearTour, tour: step }}
                disabled={tour?.busy}
                className="case-link"
              >
                {link} <ArrowRight aria-hidden="true" size={16} />
              </Link>
            </li>
          ))}
        </ul>
      </section>

      <EvidenceStrip />

      {data && (
        <section
          aria-label="Customers"
          className="space-y-4 border-t border-ink pt-6"
        >
          <h2>Open a customer file</h2>
          <ul className="grid gap-3 sm:grid-cols-3">
            {data.customers.map((customer) => (
              <li key={customer.id} className="case-panel">
                <Link
                  className="flex min-h-11 flex-col gap-2 p-4 text-ink hover:bg-offset"
                  to="/c/$customer"
                  params={{ customer: customer.id }}
                  aria-label={customer.name}
                >
                  <span className="eyebrow">{customer.id} · Synthetic</span>
                  <span className="flex items-center justify-between gap-2 font-display text-2xl">
                    {customer.name} <ArrowRight size={16} aria-hidden="true" />
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
