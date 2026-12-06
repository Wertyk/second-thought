import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/graph/$customer")({
  component: () => <h1>Graph</h1>,
});
