import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { calibrationQuery } from "@/shared/api/memory-queries";
import { label, percent } from "@/shared/lib/format";

export const Route = createFileRoute("/calibration")({
  component: Calibration,
});

function Calibration() {
  const { data, error, isPending } = useQuery(calibrationQuery);
  return (
    <div className="space-y-4">
      <h1>Calibration</h1>
      {isPending && <p role="status">Loading calibration…</p>}
      {error && (
        <p role="alert" className="text-red-800">
          {error.message}
        </p>
      )}
      {data && (
        <section aria-labelledby="source-reliability" className="space-y-2">
          <h2 id="source-reliability">Source reliability</h2>
          <table className="w-full border-collapse text-left text-sm">
            <thead className="border-b border-stone-300">
              <tr>
                <th scope="col" className="py-2">
                  Source
                </th>
                <th scope="col" className="py-2 text-right">
                  Mean
                </th>
                <th scope="col" className="py-2 text-right">
                  Observations
                </th>
              </tr>
            </thead>
            <tbody>
              {data.sources.map((row) => (
                <tr key={row.source} className="border-b border-stone-200">
                  <th scope="row" className="py-2 font-medium">
                    {label(row.source)}
                  </th>
                  <td className="py-2 text-right tabular-nums">
                    {percent(row.mean)}
                  </td>
                  <td className="py-2 text-right tabular-nums">{row.n}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </div>
  );
}
