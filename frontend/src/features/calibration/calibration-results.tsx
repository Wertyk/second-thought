import { Link } from "@tanstack/react-router";
import { lazy, Suspense, useMemo } from "react";
import type { components } from "@/shared/api/schema";
import { percent } from "@/shared/lib/format";
import { Disclosure } from "@/shared/ui/disclosure";
import {
  binRange,
  type CalibrationSeries,
  calibrationComparison,
  calibrationSeries,
  calibrationVerdict,
  sourceReliabilityLabel,
} from "./calibration-data";

const ReliabilityChart = lazy(() => import("./reliability-chart"));
type Schema = components["schemas"];
type SourceBeta = Omit<Schema["SourceReliability"], "interval_90"> & {
  interval_90: number[];
};
type Calibration = Omit<Schema["CalibrationResponse"], "sources"> & {
  sources: SourceBeta[];
};

function SeriesSummary({ series }: { series: CalibrationSeries[] }) {
  return (
    <ul
      aria-label="Series metrics"
      className="divide-y divide-dashed divide-rule-strong text-sm"
    >
      {series.map((row) => (
        <li key={row.key} className="space-y-0.5 px-3 py-1.5">
          <div className="flex items-center gap-2 font-semibold">
            <span
              aria-hidden="true"
              className={`size-2.5 shrink-0 border-2 ${row.pointStyle === "circle" ? "rounded-full border-doubt" : "border-verified bg-verified"}`}
            />
            {row.policy}
          </div>
          <p className="text-xs text-body">
            {row.provenance}
            {row.runId && (
              <>
                {" "}
                · <span className="break-all font-mono">{row.runId}</span>
              </>
            )}
          </p>
          <p className="font-mono text-xs text-body">
            {row.n > 0
              ? `ECE ${percent(row.ece)} · Brier ${row.brier.toFixed(3)} · n = ${row.n}`
              : "No observations yet"}
          </p>
        </li>
      ))}
    </ul>
  );
}

function BinDetails({ series }: { series: CalibrationSeries[] }) {
  return (
    <Disclosure label="Bin details">
      {series.map((row) => (
        <div key={row.key} className="case-table-box">
          <table className="case-table w-full min-w-[22rem] border-collapse text-sm tabular-nums">
            <caption className="py-1 text-left font-semibold">
              {row.title}
            </caption>
            <thead className="border-b border-rule-strong text-right">
              <tr>
                <th scope="col" className="py-1 text-left">
                  Bin
                </th>
                <th scope="col" className="py-1">
                  n
                </th>
                <th scope="col" className="py-1">
                  Mean confidence
                </th>
                <th scope="col" className="py-1">
                  Observed frequency
                </th>
              </tr>
            </thead>
            <tbody>
              {row.bins.map((bin) => (
                <tr key={bin.low} className="border-b border-rule text-right">
                  <th scope="row" className="py-1 text-left font-medium">
                    {binRange(bin)}
                  </th>
                  <td>{bin.n}</td>
                  <td>{bin.n ? percent(bin.mean_confidence) : "—"}</td>
                  <td>{bin.n ? percent(bin.observed_frequency) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </Disclosure>
  );
}

function SourceBetas({ sources }: { sources: Calibration["sources"] }) {
  return (
    <section
      aria-labelledby="source-reliability"
      className="space-y-3 border-t border-ink pt-4"
    >
      <h2 id="source-reliability">Source reliability</h2>
      <p className="text-sm text-body">
        Confirm and Correct update these source estimates in your session.
      </p>
      {sources.length === 0 ? (
        <p className="text-sm text-body">No source estimates available yet.</p>
      ) : (
        <div className="case-table-box">
          <table className="case-table w-full min-w-[37rem] border-collapse text-sm tabular-nums">
            <thead className="border-b border-rule-strong text-right">
              <tr>
                <th scope="col" className="py-1.5 text-left">
                  Source
                </th>
                <th scope="col" className="py-1.5">
                  Beta (α, β)
                </th>
                <th scope="col" className="py-1">
                  Beta mean
                </th>
                <th scope="col" className="py-1.5">
                  90% interval
                </th>
                <th scope="col" className="py-1.5">
                  Observations
                </th>
              </tr>
            </thead>
            <tbody>
              {sources.map((row) => (
                <tr
                  key={row.source}
                  className="border-b border-rule text-right last:border-0"
                >
                  <th
                    scope="row"
                    title={row.source}
                    className="py-1.5 text-left font-medium"
                  >
                    {sourceReliabilityLabel(row.source)}
                  </th>
                  <td className="font-mono">
                    {row.alpha}, {row.beta}
                  </td>
                  <td className="font-mono">{percent(row.mean)}</td>
                  <td>{row.interval_90.map(percent).join("–")}</td>
                  <td>{row.n}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function CalibrationResults({ data }: { data: Calibration }) {
  const series = useMemo(
    () => data.series.map(calibrationSeries),
    [data.series],
  );

  const comparison = calibrationComparison(series);
  const overconfident = comparison?.thought.points.reduce<
    CalibrationSeries["points"][number] | undefined
  >((largest, point) => {
    const weight = point.n * (point.x - point.y);
    const maximum = largest ? largest.n * (largest.x - largest.y) : 0;
    return weight > maximum ? point : largest;
  }, undefined);

  return (
    <>
      <section
        aria-labelledby="reliability-diagram"
        className="min-w-0 space-y-4 border-t border-ink pt-4"
      >
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="reliability-diagram">Reliability diagram</h2>
          {data.synthetic && (
            <p className="text-xs text-body">Includes synthetic data</p>
          )}
        </div>
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
          {series.some((row) => row.n > 0) ? (
            <figure className="exhibit p-3 sm:p-5">
              <Suspense
                fallback={
                  <p role="status" className="h-64 text-sm">
                    Loading diagram…
                  </p>
                }
              >
                <ReliabilityChart series={series} />
              </Suspense>
              <figcaption className="mt-2 text-sm text-muted">
                The dashed line marks perfect calibration. Larger points
                represent more observations.
              </figcaption>
            </figure>
          ) : (
            <p className="text-sm text-body">No outcomes to plot yet.</p>
          )}
          <div className="min-w-0 space-y-4">
            {comparison && (
              <dl className="grid gap-3 sm:grid-cols-2">
                {(
                  [
                    ["brier", "Brier score"],
                    ["ece", "Expected calibration error (ECE)"],
                  ] as const
                ).map(([field, title]) => {
                  const thought = comparison.thought[field];
                  const baseline = comparison.baseline[field];
                  const verdict = calibrationVerdict(thought, baseline);
                  return (
                    <div className="case-panel space-y-2 p-4" key={field}>
                      <dt className="text-sm font-semibold text-ink">
                        {title}
                      </dt>
                      <dd className="font-display text-4xl leading-none text-verified">
                        {thought.toFixed(3)}
                      </dd>
                      <dd className="text-sm">
                        Typical memory{" "}
                        <span className="font-mono">{baseline.toFixed(3)}</span>
                      </dd>
                      <dd
                        className={`eyebrow ${verdict === "We lose" ? "text-doubt" : "text-ink"}`}
                      >
                        {verdict} · lower is better
                      </dd>
                    </div>
                  );
                })}
              </dl>
            )}
            {comparison &&
              comparison.thought.ece > comparison.baseline.ece &&
              overconfident && (
                <div className="case-panel space-y-2 p-4">
                  <h3 className="text-2xl">Where confidence runs high</h3>
                  <p className="text-sm">
                    In the {overconfident.range} bin, Second Thought averaged{" "}
                    {percent(overconfident.x)} confidence. The outcome held in{" "}
                    {percent(overconfident.y)} of {overconfident.n}{" "}
                    {overconfident.n === 1 ? "observation" : "observations"}.
                  </p>
                </div>
              )}
            {series.length > 0 && <SeriesSummary series={series} />}
            <Link to="/eval" className="case-link">
              See the evaluation notes
            </Link>
          </div>
        </div>
        {series.some((row) => row.bins.length > 0) && (
          <BinDetails series={series} />
        )}
      </section>
      <SourceBetas sources={data.sources} />
    </>
  );
}
