import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowUpRight } from "lucide-react";
import { evaluationQuery } from "@/shared/api/eval-queries";
import { evalMetricPair } from "@/shared/lib/eval-metrics";
import { formatRatio } from "@/shared/lib/format";

const highlights = [
  {
    title: "Unsafe actions taken",
    suite: "own",
    split: "dev",
    category: "overall",
    metric: "unsafe_action_rate",
    context: "Own suite · development",
    baseline: "Typical memory",
  },
  {
    title: "Leaks after forgetting",
    suite: "own",
    split: "dev",
    category: "overall",
    metric: "leak_rate",
    context: "Own suite · development",
    baseline: "Typical memory",
  },
  {
    title: "ForgetEval checks passed",
    suite: "forgeteval",
    split: "Deterministic template",
    category: "overall",
    metric: "forgeteval_pass_rate",
    context: "ForgetEval · deterministic template",
    baseline: "Typical memory",
  },
  {
    title: "MEME cascade episodes passed",
    suite: "meme",
    split: "dev",
    category: "Cas",
    metric: "real_pass_rate",
    context: "MEME · transcript ingestion",
    baseline: "Raw-vector baseline",
  },
] as const;

export function EvidenceStrip() {
  const results = useQuery(evaluationQuery);
  return (
    <section
      aria-labelledby="measured"
      className="space-y-4 border-t border-ink pt-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="measured">Measured, not claimed</h2>
        <Link to="/eval" className="case-link">
          See the evaluation <ArrowUpRight aria-hidden="true" size={15} />
        </Link>
      </div>
      <dl className="grid gap-px border border-rule-strong bg-rule-strong sm:grid-cols-2 lg:grid-cols-4">
        {highlights.map(
          ({ title, suite, split, category, metric, context, baseline }) => {
            const result = results.data?.suites.find(
              ({ name, split: nameOfSplit }) =>
                name.toLowerCase() === suite && nameOfSplit === split,
            );
            const { thought, baseline: comparison } = evalMetricPair(
              result?.metrics,
              metric,
              category,
            );

            return (
              <div key={title} className="space-y-2 bg-panel p-4">
                <dt className="text-sm font-semibold text-ink">{title}</dt>
                <dd>
                  {thought?.denominator ? (
                    <span className="block font-display text-4xl leading-none text-verified">
                      {formatRatio(thought.numerator, thought.denominator, "/")}
                      <span className="sr-only"> Second Thought</span>
                    </span>
                  ) : (
                    <span className="block text-sm text-muted">
                      {results.isPending ? "Loading…" : "Result unavailable"}
                    </span>
                  )}
                  {comparison?.denominator ? (
                    <span className="mt-1 block text-sm">
                      <span className="font-mono">
                        {formatRatio(
                          comparison.numerator,
                          comparison.denominator,
                          "/",
                        )}
                      </span>{" "}
                      {baseline}
                    </span>
                  ) : null}
                  <span className="eyebrow mt-3 block">{context}</span>
                </dd>
              </div>
            );
          },
        )}
      </dl>
    </section>
  );
}
