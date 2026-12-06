import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { CalibrationResults } from "@/features/calibration/calibration-results";
import { calibrationQuery } from "@/shared/api/memory-queries";

export const Route = createFileRoute("/calibration")({
  component: Calibration,
});

function Calibration() {
  const { data, error, isPending } = useQuery(calibrationQuery);
  return (
    <div className="space-y-6">
      <header className="space-y-2">
        <h1>Calibration</h1>
        <p>How often does the evidence justify the confidence we report?</p>
      </header>
      {isPending && <p role="status">Loading calibration…</p>}
      {error && (
        <p role="alert" className="text-doubt">
          {error.message}
        </p>
      )}
      {data && <CalibrationResults data={data} />}
    </div>
  );
}
