import { createFileRoute } from "@tanstack/react-router";
import { GraphView } from "@/features/graph/graph-view";
import { useTour } from "@/features/tour/tour-context";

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
  const tour = useTour();
  const rewind = tour?.search.tour === 5;
  const date = rewind
    ? tour.search.beat
      ? "2026-11-22"
      : "2026-11-20"
    : undefined;

  return (
    <GraphView
      key={JSON.stringify([customer, receipt, beliefs, rewind])}
      customer={customer}
      beliefs={beliefs}
      receipt={receipt}
      tourDate={date}
    />
  );
}
