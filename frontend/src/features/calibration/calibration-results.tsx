import { lazy, Suspense, useMemo } from "react";
import type { components } from "@/shared/api/schema";
import { label, percent } from "@/shared/lib/format";
import { Disclosure } from "@/shared/ui/disclosure";
import {
  binRange,
  type CalibrationSeries,
  calibrationSeries,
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
      className="divide-y divide-stone-200 rounded-md border border-stone-200 text-sm"
    >
      {series.map((row) => (
        <li key={row.key} className="space-y-0.5 px-3 py-1.5">
          <div className="flex items-center gap-2 font-semibold">
            <span
              aria-hidden="true"
              className={`size-2.5 shrink-0 border-2 ${row.pointStyle === "circle" ? "rounded-full" : "rotate-45"}`}
              style={{
                borderColor: row.color,
                backgroundColor: row.published ? "transparent" : row.color,
              }}
            />
            {row.policy}
          </div>
          <p className="text-xs text-stone-700">
            {row.provenance}
            {row.runId && (
              <>
                {" "}
                · <span className="break-all font-mono">{row.runId}</span>
              </>
            )}
          </p>
          <p className="text-xs tabular-nums text-stone-800">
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
        <table
          key={row.key}
          className="w-full border-collapse text-sm tabular-nums"
        >
          <caption className="py-1 text-left font-semibold">
            {row.title}
          </caption>
          <thead className="border-b border-stone-300 text-right">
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
              <tr
                key={bin.low}
                className="border-b border-stone-200 text-right"
              >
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
      ))}
    </Disclosure>
  );
}

function SourceBetas({ sources }: { sources: Calibration["sources"] }) {
  return (
    <section
      aria-labelledby="source-reliability"
      className="space-y-2 rounded-lg border border-stone-200 bg-white p-3"
    >
      <h2 id="source-reliability">Source reliability</h2>
      <p className="text-sm text-stone-700">
        Confirm and Correct update these source estimates in your session.
      </p>
      {sources.length === 0 ? (
        <p className="text-sm text-stone-700">
          No source estimates available yet.
        </p>
      ) : (
        <table className="w-full border-collapse text-sm tabular-nums">
          <thead className="border-b border-stone-300 text-right">
            <tr>
              <th scope="col" className="py-1.5 text-left">
                Source
              </th>
              <th scope="col" className="py-1.5">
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
                className="border-b border-stone-200 text-right last:border-0"
              >
                <th scope="row" className="py-1.5 text-left font-medium">
                  {label(row.source)}
                </th>
                <td>{percent(row.mean)}</td>
                <td>{row.interval_90.map(percent).join("–")}</td>
                <td>{row.n}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

export function CalibrationResults({ data }: { data: Calibration }) {
  const series = useMemo(
    () => data.series.map(calibrationSeries),
    [data.series],
  );

  return (
    <>
      <section
        aria-labelledby="reliability-diagram"
        className="space-y-3 rounded-lg border border-stone-200 bg-white p-3"
      >
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="reliability-diagram">Reliability diagram</h2>
          {data.synthetic && (
            <p className="text-xs text-stone-700">Includes synthetic data</p>
          )}
        </div>
        <div className="grid items-start gap-3 sm:grid-cols-[3fr_2fr]">
          {series.some((row) => row.n > 0) ? (
            <figure className="min-w-0">
              <Suspense
                fallback={
                  <p role="status" className="h-64 text-sm">
                    Loading diagram…
                  </p>
                }
              >
                <ReliabilityChart series={series} />
              </Suspense>
              <figcaption className="text-xs text-stone-700">
                The dashed line marks perfect calibration.
              </figcaption>
            </figure>
          ) : (
            <p className="text-sm text-stone-700">No outcomes to plot yet.</p>
          )}
          {series.length > 0 && <SeriesSummary series={series} />}
        </div>
        {series.some((row) => row.bins.length > 0) && (
          <BinDetails series={series} />
        )}
      </section>
      <SourceBetas sources={data.sources} />
    </>
  );
}
