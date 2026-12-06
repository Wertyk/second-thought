import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  ArrowRight,
  GitFork,
  Layers2,
  Play,
  RotateCcw,
  ShieldCheck,
} from "lucide-react";
import { useTour } from "@/features/tour/tour-context";
import { clearTour } from "@/features/tour/tour-state";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import { demoClock, usd } from "@/shared/lib/format";

const moments = [
  {
    step: 1,
    title: "Paused delivery",
    description: "See how a change makes four beliefs stale.",
    icon: GitFork,
  },
  {
    step: 2,
    title: "Loyalty echo",
    description: "Trace five mentions to a single source.",
    icon: Layers2,
  },
  {
    step: 3,
    title: "Signed forgetting",
    description: "Verify deletion and inspect the leak probes.",
    icon: ShieldCheck,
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

  return (
    <div className="space-y-7">
      <section aria-labelledby="pitch" className="space-y-4 pt-5 sm:pt-10">
        <h1
          id="pitch"
          className="max-w-3xl text-4xl leading-[1.05] font-semibold tracking-tight text-teal-950 sm:text-6xl"
        >
          Memory that knows it might be wrong
        </h1>
        <div className="max-w-2xl space-y-1 text-base leading-relaxed text-stone-700 sm:text-lg">
          <p>
            Second Thought traces what an agent remembers back to the evidence.
          </p>
          <p>
            It pauses risky actions when facts change and proves what it
            forgets.
          </p>
        </div>
        <button
          type="button"
          className="inline-flex items-center gap-2 rounded-lg bg-teal-900 px-4 py-2.5 font-semibold text-white hover:bg-teal-800 disabled:opacity-60"
          disabled={tour?.busy || !data}
          onClick={() => tour?.start()}
        >
          <Play aria-hidden="true" size={17} />
          Start the 2-minute tour
        </button>
      </section>

      {isPending && <p role="status">Loading demo metadata…</p>}
      {error && (
        <p role="alert" className="text-sm text-red-800">
          {error.message}
        </p>
      )}
      {tour?.busy && (
        <p role="status" className="text-sm text-stone-700">
          Resetting the demo…
        </p>
      )}
      {tour?.error && !tour.search.tour && !tour.search.autoplay && (
        <p role="alert" className="text-sm text-red-800">
          {tour.error}
        </p>
      )}
      {data && (
        <>
          <section
            aria-label="Demo session"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-stone-200 bg-white px-4 py-3"
          >
            <dl className="flex flex-wrap items-baseline gap-x-6 gap-y-1 text-sm">
              <div className="flex gap-1">
                <dt className="text-stone-600">{"Demo time: "}</dt>
                <dd>
                  <time
                    className="font-medium tabular-nums"
                    dateTime={data.now}
                  >
                    {demoClock(data.now)}
                  </time>
                </dd>
              </div>
              <div className="flex items-baseline gap-1.5">
                <dt className="text-stone-600">Mode:</dt>
                <dd className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <span className="rounded border border-teal-200 bg-teal-50 px-1.5 font-medium text-teal-950">
                    {data.llm_mode}
                  </span>
                  <ModelStatus mode={data.llm_mode} miss={data.replay_miss} />
                </dd>
              </div>
              {(data.llm_mode === "live" ||
                (data.llm_mode === "replay" &&
                  data.replay_miss === "live")) && (
                <div className="flex gap-1">
                  <dt className="text-stone-600">Daily budget remaining:</dt>
                  <dd className="font-medium tabular-nums">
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

          <section aria-labelledby="customers" className="space-y-2">
            <h2 id="customers">Customers</h2>
            <ul className="flex flex-wrap gap-2">
              {data.customers.map((customer) => (
                <li key={customer.id}>
                  <Link
                    className="chat-control bg-white"
                    to="/c/$customer"
                    params={{ customer: customer.id }}
                  >
                    {customer.name} <ArrowRight size={14} aria-hidden="true" />
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}

      <section aria-labelledby="moments" className="space-y-2">
        <h2 id="moments">Three demo moments</h2>
        <ul className="grid gap-2 sm:grid-cols-3">
          {moments.map(({ step, title, description, icon: Icon }) => (
            <li key={step}>
              <Link
                to="/"
                search={{ ...clearTour, tour: step }}
                disabled={tour?.busy}
                className="flex h-full w-full items-start gap-2.5 rounded-lg border border-stone-200 bg-white p-3 text-left hover:border-teal-700"
              >
                <Icon
                  className="mt-0.5 shrink-0 text-teal-800"
                  size={18}
                  aria-hidden="true"
                />
                <span className="space-y-0.5">
                  <strong className="block text-sm font-semibold text-teal-950">
                    {title}
                  </strong>
                  <span className="block text-sm text-stone-700">
                    {description}
                  </span>
                </span>
                <ArrowRight
                  className="ml-auto shrink-0 text-teal-800"
                  size={16}
                  aria-hidden="true"
                />
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
