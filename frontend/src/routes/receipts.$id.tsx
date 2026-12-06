import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/receipts/$id")({
  component: () => <h1>Receipt</h1>,
});
