import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/c/$customer")({
  component: () => <h1>Split chat</h1>,
});
