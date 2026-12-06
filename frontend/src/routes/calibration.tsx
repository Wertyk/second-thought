import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/calibration")({
  component: () => <h1>Calibration</h1>,
});
