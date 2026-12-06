import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/eval")({
  component: () => <h1>Evaluation</h1>,
});
