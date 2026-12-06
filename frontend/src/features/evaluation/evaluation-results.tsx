import { Tabs } from "radix-ui";
import { useId } from "react";
import type { components } from "@/shared/api/schema";
import { label, percent } from "@/shared/lib/format";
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
  if (policy === "second_thought" || policy === "second-thought")
    return "Second Thought";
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
      <span className="block font-medium">{format(value)}</span>
      {denominator > 0 && (
        <span className="block text-xs text-stone-700">
          {numerator == null
            ? `${denominator} samples`
            : `${numerator} / ${denominator}`}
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
    <div className="overflow-x-auto">
      <table
        aria-label={name}
        className="w-full border-collapse text-sm tabular-nums"
      >
        <thead className="border-b border-stone-300 bg-stone-100 text-right align-bottom">
          <tr>
            <th scope="col" className="px-2 py-1.5 text-left">
              Metric
            </th>
            {policies.map((policy) => (
              <th key={policy} scope="col" className="px-2 py-1.5">
                {policyTitle(policy)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-stone-200">
          {[...rows].map(([key, entries]) => {
            const first = entries[0];
            if (!first) return null;
            return (
              <tr key={key}>
                <th scope="row" className="px-2 py-1.5 text-left font-medium">
                  {first.name === "ece" ? "ECE" : label(first.name)}
                  {first.category !== "overall" && (
                    <span className="block text-xs font-normal text-stone-700">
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
                      className="whitespace-nowrap px-2 py-1.5 text-right"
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
    <section
      aria-label={title}
      className="space-y-2 rounded-lg border border-stone-200 bg-white p-3"
    >
      <h2>{title}</h2>
      {config && <RunConfig config={config} synthetic={synthetic} />}
      {metrics.length > 0 ? (
        <MetricTable
          name={`${title} metrics`}
          metrics={overall.length ? overall : categories}
        />
      ) : (
        <p className="text-sm text-stone-700">
          No metrics reported for this split yet.
        </p>
      )}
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
    <section
      aria-labelledby={headingId}
      className="space-y-2 rounded-md bg-stone-50 p-2.5"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 id={headingId} className="font-semibold">
          Run configuration
        </h3>
        {synthetic && <p className="text-xs text-stone-700">Synthetic data</p>}
      </div>
      <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
        {fields.map(([name, value]) => (
          <div key={name}>
            <dt className="text-xs font-medium text-stone-700">{name}</dt>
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
      className="space-y-2 rounded-lg border border-stone-200 bg-white p-3"
    >
      <h2>Where it breaks</h2>
      {reported.length === 0 && (
        <p className="text-sm text-stone-700">Results are preliminary.</p>
      )}
      {reported.map((suite) => (
        <div key={suite.split} className="space-y-1 text-sm">
          <h3 className="font-medium">{splitTitle(suite.split)} run notes</h3>
          <ul className="list-disc space-y-0.5 pl-5 text-stone-700">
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
          </ul>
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
      className="space-y-3"
    >
      <Tabs.List
        aria-label="Evaluation suites"
        className="flex flex-wrap gap-2"
      >
        {[...tabs].map(([id, name]) => (
          <Tabs.Trigger
            key={id}
            value={id}
            className="chat-control data-[state=active]:border-teal-900 data-[state=active]:bg-teal-900 data-[state=active]:text-white"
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
          <Tabs.Content key={id} value={id} className="space-y-3">
            <WhereItBreaks suites={suites} />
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
              <p className="text-sm text-stone-700">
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
              <p className="text-sm text-stone-700">
                Held-out evaluation not run yet.
              </p>
            )}
          </Tabs.Content>
        );
      })}
    </Tabs.Root>
  );
}
