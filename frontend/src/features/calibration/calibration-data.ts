import type { components } from "@/shared/api/schema";
import { percent } from "@/shared/lib/format";

type Series = components["schemas"]["CalibrationSeries"];

export function calibrationSeries(series: Series) {
  const { agent, bins, brier, ece, run_id: runId, source } = series;
  const policy = agent === "second_thought" ? "Second Thought" : "Naive";
  const published = source === "eval";
  const provenance = published ? "Published eval" : "Session";
  const evaluationLabel = runId ?? (published ? "Run ID unavailable" : null);
  const title = [policy, provenance, evaluationLabel]
    .filter(Boolean)
    .join(" · ");

  return {
    key: JSON.stringify([agent, source, runId]),
    policy,
    provenance,
    runId: evaluationLabel,
    title,
    bins,
    brier,
    ece,
    n: bins.reduce((total, bin) => total + bin.n, 0),
    color: agent === "second_thought" ? "#0f766e" : "#b45309",
    pointStyle:
      agent === "second_thought" ? ("circle" as const) : ("rectRot" as const),
    published,
    points: bins
      .filter(({ n }) => n > 0)
      .map((bin) => ({
        x: bin.mean_confidence,
        y: bin.observed_frequency,
        n: bin.n,
        range: binRange(bin),
      })),
  };
}

export type CalibrationSeries = ReturnType<typeof calibrationSeries>;

export function binRange({
  low,
  high,
}: Pick<Series["bins"][number], "low" | "high">) {
  return `${percent(low)}–${percent(high)}`;
}
