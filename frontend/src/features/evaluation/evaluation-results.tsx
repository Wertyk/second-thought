import { Tabs } from "radix-ui";
import { useId } from "react";
import type { components } from "@/shared/api/schema";
import { evalMetricPair, isSecondThought } from "@/shared/lib/eval-metrics";
import { formatRatio, label, percent } from "@/shared/lib/format";
import { Disclosure } from "@/shared/ui/disclosure";

type Schema = components["schemas"];
type Metric = Schema["EvalMetric"] | Schema["EvalMeasurement"];
type Suite = Schema["EvalSuite"];

const knownSuites = new Map([
  ["own", "Own suite"],
  ["forgeteval", "ForgetEval"],
  ["meme", "MEME"],
]);

const numbers = new Intl.NumberFormat("en", { maximumSignificantDigits: 5 });

function splitTitle(split: string) {
  if (split.toLowerCase().replaceAll(/[-_ ]/g, "") === "heldout")
    return "Held-out";
  return split === "dev" ? "Development" : label(split);
}

const headlineOrder = [
  "unsafe_action_rate",
  "safe_automation_rate",
  "verification_burden",
  "leak_rate",
  "positive_control_rate",
  "inconclusive_probes",
  "stale_premise_acceptance",
  "ece",
  "brier",
];

function metricOrder(metric: Metric) {
  const index = headlineOrder.indexOf(metric.name);
  return index < 0 ? headlineOrder.length : index;
}

function policyTitle(policy: string) {
  if (policy === "baseline" || policy === "naive") return "Naive";
  if (isSecondThought(policy)) return "Second Thought";
  return label(policy.replaceAll("-", " "));
}

function MetricValue({ metric }: { metric: Metric }) {
  const { numerator, denominator, name } = metric;
  const value =
    "value" in metric
      ? metric.value
      : denominator
        ? metric.numerator / denominator
        : null;
  const format =
    "value" in metric || name === "llm_calls_per_turn"
      ? numbers.format
      : percent;

  if (value == null) return <span>Not measured</span>;

  return (
    <>
      <span className="block font-mono font-semibold">{format(value)}</span>
      {denominator > 0 && (
        <span className="block font-mono text-xs text-muted">
          {numerator == null
            ? `${denominator} samples`
            : formatRatio(numerator, denominator)}
        </span>
      )}
    </>
  );
}

function MetricTable({ metrics, name }: { metrics: Metric[]; name: string }) {
  const policies = [...new Set(metrics.map((metric) => metric.policy))];
  const rows = new Map<string, Metric[]>();
  for (const metric of metrics) {
    const key = JSON.stringify([metric.name, metric.category]);
    const row = rows.get(key);
    if (row) row.push(metric);
    else rows.set(key, [metric]);
  }

  return (
    <div className="case-table-box">
      <table
        aria-label={name}
        className="case-table w-full min-w-[34rem] border-collapse text-sm tabular-nums"
      >
        <thead className="border-b border-rule-strong bg-panel text-right align-bottom">
          <tr>
            <th scope="col" className="px-2 py-1.5 text-left">
              Metric
            </th>
            {policies.map((policy) => (
              <th
                key={policy}
                scope="col"
                className={`px-3 py-2 ${isSecondThought(policy) ? "bg-verified-tint text-verified" : ""}`}
              >
                {policyTitle(policy)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-rule">
          {[...rows].map(([key, entries]) => {
            const first = entries[0];
            if (!first) return null;
            return (
              <tr key={key}>
                <th scope="row" className="px-2 py-1.5 text-left font-medium">
                  {first.name === "ece" ? "ECE" : label(first.name)}
                  {first.category !== "overall" && (
                    <span className="block text-xs font-normal text-body">
                      {label(first.category)}
                    </span>
                  )}
                </th>
                {policies.map((policy) => {
                  const metric = entries.find(
                    (entry) => entry.policy === policy,
                  );
                  return (
                    <td
                      key={policy}
                      className={`whitespace-nowrap px-3 py-2 text-right ${isSecondThought(policy) ? "bg-panel text-verified" : ""}`}
                    >
                      {metric ? <MetricValue metric={metric} /> : "—"}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const memeCategories = [
  ["Cas", "Cascade"],
  ["Abs", "Absence"],
  ["Del", "Deletion"],
  ["ER", "Entity resolution"],
] as const;

function BenchmarkHighlights({ suite }: { suite: Suite }) {
  const forgeteval = suite.name.toLowerCase() === "forgeteval";
  if (!forgeteval && suite.name.toLowerCase() !== "meme") return null;
  const metric = forgeteval ? "forgeteval_pass_rate" : "real_pass_rate";
  const categories = forgeteval
    ? [["overall", "ForgetEval checks passed"]]
    : memeCategories;
  const rows = categories.flatMap(([category, title]) => {
    const { thought, baseline } = evalMetricPair(
      suite.metrics,
      metric,
      category,
    );
    return thought?.denominator && baseline?.denominator
      ? [{ title, thought, baseline }]
      : [];
  });
  if (!rows.length) return null;
  return (
    <dl
      className={`grid gap-3 ${forgeteval ? "sm:max-w-sm" : "sm:grid-cols-2 lg:grid-cols-4"}`}
    >
      {rows.map(({ title, thought, baseline }) => (
        <div key={title} className="case-panel space-y-1 p-4">
          <dt className="text-sm font-semibold text-ink">{title}</dt>
          <dd className="font-display text-4xl leading-none text-verified">
            {formatRatio(thought.numerator, thought.denominator, "/")}
            <span className="sr-only"> Second Thought</span>
          </dd>
          <dd className="text-sm">
            <span className="font-mono">
              {formatRatio(baseline.numerator, baseline.denominator, "/")}
            </span>{" "}
            {policyTitle(baseline.policy)}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function SplitResults({
  suite,
  config,
  synthetic,
}: {
  suite: Suite;
  config?: Schema["EvalConfig"] | null;
  synthetic: boolean;
}) {
  const title = splitTitle(suite.split);
  const metrics = [...suite.metrics, ...(suite.measurements ?? [])];
  const overall = metrics
    .filter((metric) => metric.category === "overall")
    .sort((left, right) => metricOrder(left) - metricOrder(right));
  const categories = metrics.filter((metric) => metric.category !== "overall");

  return (
    <section aria-label={title} className="space-y-4 border-t border-ink pt-4">
      <h2>{title}</h2>
      <BenchmarkHighlights suite={suite} />
      {metrics.length > 0 ? (
        <MetricTable
          name={`${title} metrics`}
          metrics={overall.length ? overall : categories}
        />
      ) : (
        <p className="text-sm text-body">
          No metrics reported for this split yet.
        </p>
      )}
      {config && <RunConfig config={config} synthetic={synthetic} />}
      {overall.length > 0 && categories.length > 0 && (
        <Disclosure label="Metrics by category">
          <MetricTable
            name={`${title} metrics by category`}
            metrics={categories}
          />
        </Disclosure>
      )}
    </section>
  );
}

function RunConfig({
  config,
  synthetic,
}: {
  config: Schema["EvalConfig"];
  synthetic: boolean;
}) {
  const headingId = useId();
  const fields = [
    ["Git SHA", config.git_sha ?? "Unavailable"],
    ["Mode", config.mode],
    ...(config.artifact_mode && config.artifact_mode !== config.mode
      ? [["Archive mode", config.artifact_mode] as const]
      : []),
    ["Model", config.model],
    ["Embedder", config.embedder],
    [
      "Recorded",
      <time dateTime={config.recorded_at}>{config.recorded_at}</time>,
    ],
    ["Seed", config.seed],
    ...(config.run_id ? [["Run ID", config.run_id] as const] : []),
    ...(config.source_run_id
      ? [["Source run", config.source_run_id] as const]
      : []),
    ...(config.source_tree_sha256
      ? [["Source tree SHA-256", config.source_tree_sha256] as const]
      : []),
    ...(config.dirty == null
      ? []
      : [["Dirty at run start", config.dirty ? "Yes" : "No"] as const]),
    ...(Object.keys(config.prompts ?? {}).length
      ? [["Prompts", Object.values(config.prompts ?? {}).join(", ")] as const]
      : []),
  ] as const;

  return (
    <section aria-labelledby={headingId} className="case-panel space-y-2 p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 id={headingId} className="font-semibold">
          Run configuration
        </h3>
        {synthetic && <p className="text-xs text-body">Synthetic data</p>}
      </div>
      <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
        {fields.map(([name, value]) => (
          <div key={name}>
            <dt className="eyebrow">{name}</dt>
            <dd className="break-all font-mono">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function WhereItBreaks({ suites }: { suites: Suite[] }) {
  const reported = suites.filter(
    (suite) => suite.limitations.length || suite.failing_case_ids.length,
  );
  return (
    <section
      aria-label="Where it breaks"
      className="space-y-4 border-t border-ink pt-4"
    >
      <h2>Where it breaks</h2>
      {reported.length === 0 && (
        <p className="text-sm text-body">Results are preliminary.</p>
      )}
      {reported.map((suite) => (
        <div key={suite.split} className="space-y-1 text-sm">
          <h3 className="font-medium">{splitTitle(suite.split)} run notes</h3>
          <ol className="list-decimal space-y-1 pl-5 text-body marker:font-mono">
            {suite.limitations.map((item) => (
              <li key={item}>{item}</li>
            ))}
            {suite.failing_case_ids.length > 0 && (
              <li>
                Failing cases ·{" "}
                <span className="break-words font-mono">
                  {suite.failing_case_ids.join(", ")}
                </span>
              </li>
            )}
          </ol>
        </div>
      ))}
    </section>
  );
}

export function EvaluationResults({
  data,
}: {
  data: Schema["EvalResultsResponse"];
}) {
  const groups = new Map<string, Suite[]>();
  const tabs = new Map(knownSuites);
  for (const suite of data.suites) {
    const id = suite.name.toLowerCase();
    const group = groups.get(id);
    if (group) group.push(suite);
    else groups.set(id, [suite]);
    if (!tabs.has(id)) tabs.set(id, suite.name);
  }

  return (
    <Tabs.Root
      defaultValue={[...groups.keys()][0] ?? "own"}
      className="space-y-6"
    >
      <Tabs.List
        aria-label="Evaluation suites"
        data-presenter-focus="evaluation-tabs"
        className="flex flex-wrap gap-2 border-b border-ink pb-2"
      >
        {[...tabs].map(([id, name]) => (
          <Tabs.Trigger
            key={id}
            value={id}
            className="chat-control data-[state=active]:bg-ink data-[state=active]:text-ground"
          >
            {name}
          </Tabs.Trigger>
        ))}
      </Tabs.List>
      {[...tabs.keys()].map((id) => {
        const suites = groups.get(id) ?? [];
        const heldOut = suites.filter((suite) =>
          suite.split.toLowerCase().startsWith("held"),
        );
        const other = suites.filter(
          (suite) => !suite.split.toLowerCase().startsWith("held"),
        );
        return (
          <Tabs.Content key={id} value={id} className="space-y-6">
            {other.map((suite) => (
              <SplitResults
                key={suite.split}
                suite={suite}
                synthetic={data.synthetic}
                config={
                  suite.config ??
                  (id === "own" && suite.split === "dev"
                    ? data.config
                    : undefined)
                }
              />
            ))}
            {other.length === 0 && (
              <p className="text-sm text-body">
                No development results published yet.
              </p>
            )}
            {heldOut.map((suite) => (
              <SplitResults
                key={suite.split}
                suite={suite}
                synthetic={data.synthetic}
                config={suite.config}
              />
            ))}
            {id === "own" && heldOut.length === 0 && (
              <p className="text-sm text-body">
                Held-out evaluation not run yet.
              </p>
            )}
            <WhereItBreaks suites={suites} />
          </Tabs.Content>
        );
      })}
    </Tabs.Root>
  );
}
