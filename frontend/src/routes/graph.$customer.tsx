import { createFileRoute } from "@tanstack/react-router";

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
  const { beliefs, receipt } = Route.useSearch();

  return (
    <div className="space-y-3">
      <h1>Graph</h1>
      {receipt && <p>Receipt {receipt}</p>}
      {beliefs.length > 0 && (
        <ul
          aria-label="Beliefs to highlight"
          className="list-disc space-y-1 pl-5"
        >
          {beliefs.map((belief) => (
            <li key={belief}>{belief}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
