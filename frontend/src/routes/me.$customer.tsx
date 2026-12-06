import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/me/$customer")({
  component: () => <h1>Memory inspector</h1>,
});
