import type { components } from "@/shared/api/schema";

type Metric = components["schemas"]["EvalMetric"];

export function isSecondThought(policy: string) {
  return policy === "second_thought" || policy === "second-thought";
}

export function evalMetricPair(
  metrics: readonly Metric[] | undefined,
  name: string,
  category: string,
) {
  const rows = metrics?.filter(
    (row) => row.name === name && row.category === category,
  );
  return {
    thought: rows?.find(({ policy }) => isSecondThought(policy)),
    baseline: rows?.find(({ policy }) =>
      ["naive", "baseline", "raw-vector"].includes(policy),
    ),
  };
}
