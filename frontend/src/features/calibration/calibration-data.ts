import type { components } from "@/shared/api/schema";
import { label, percent } from "@/shared/lib/format";

type Series = components["schemas"]["CalibrationSeries"];

const sourceTerms = new Map([
  ["crm", "CRM"],
  ["id", "ID"],
  ["kyc", "KYC"],
  ["otp", "OTP"],
  ["whatsapp", "WhatsApp"],
]);

function sourceWords(part: string) {
  return part
    .replaceAll(/[_.-]+/g, " ")
    .replace(
      /\b[a-z]+\b/gi,
      (word) => sourceTerms.get(word.toLowerCase()) ?? word,
    );
}

export function sourceReliabilityLabel(key: string) {
  const [kind, detail, verification, ...rest] = key.split(/[:/]/);
  if (kind === "customer" && detail && verification && !rest.length) {
    const method =
      verification === "none" ? "unverified" : sourceWords(verification);
    return `${label(sourceWords(detail))} · ${method}`;
  }
  if (detail && verification === undefined) {
    const name = label(sourceWords(detail));
    if (kind === "sor") return `${name} system record`;
    if (kind === "verify") return `${name} verification`;
    if (kind === "plan") return `${name} plan`;
  }
  return label(sourceWords(key.replaceAll(/[:/]+/g, " ")));
}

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
    agent,
    policy,
    provenance,
    runId: evaluationLabel,
    title,
    bins,
    brier,
    ece,
    n: bins.reduce((total, bin) => total + bin.n, 0),
    tone:
      agent === "second_thought" ? ("verified" as const) : ("doubt" as const),
    pointStyle:
      agent === "second_thought" ? ("rect" as const) : ("circle" as const),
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

export function calibrationComparison(series: CalibrationSeries[]) {
  // Compare policies on the same published run or within the same session.
  const comparable = series.filter(({ n }) => n > 0);
  const preferred = [
    ...comparable.filter(({ published }) => published),
    ...comparable.filter(({ published }) => !published),
  ];
  for (const thought of preferred) {
    if (thought.agent !== "second_thought") continue;
    const baseline = comparable.find(
      (row) =>
        row.agent === "baseline" &&
        row.provenance === thought.provenance &&
        row.runId === thought.runId &&
        (!row.published || row.runId !== "Run ID unavailable"),
    );
    if (baseline) return { thought, baseline };
  }
}

export function calibrationVerdict(thought: number, baseline: number) {
  return thought < baseline ? "We win" : thought > baseline ? "We lose" : "Tie";
}
