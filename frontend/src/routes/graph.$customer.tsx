import { createFileRoute } from "@tanstack/react-router";
import { GraphView } from "@/features/graph/graph-view";

export const Route = createFileRoute("/graph/$customer")({
  validateSearch: (search: Record<string, unknown>) => ({
    beliefs: Array.isArray(search.beliefs)
      ? search.beliefs.filter(
          (belief): belief is string => typeof belief === "string",
        )
      : [],
    receipt: typeof search.receipt === "string" ? search.receipt : undefined,
  }),
  component: Graph,
});

function Graph() {
  const { customer } = Route.useParams();
  const { beliefs, receipt } = Route.useSearch();

  return (
    <GraphView
      key={JSON.stringify([customer, receipt, beliefs])}
      customer={customer}
      beliefs={beliefs}
      receipt={receipt}
    />
  );
}
