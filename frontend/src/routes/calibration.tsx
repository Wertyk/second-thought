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
    <div className="space-y-4">
      <h1>Calibration</h1>
      {isPending && <p role="status">Loading calibration…</p>}
      {error && (
        <p role="alert" className="text-red-800">
          {error.message}
        </p>
      )}
      {data && <CalibrationResults data={data} />}
    </div>
  );
}
