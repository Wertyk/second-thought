import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/log/$customer")({
  component: () => <h1>Ledger</h1>,
});
