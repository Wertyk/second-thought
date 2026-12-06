import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { EvaluationResults } from "@/features/evaluation/evaluation-results";
import { evaluationQuery } from "@/shared/api/eval-queries";

export const Route = createFileRoute("/eval")({
  component: Evaluation,
});

function Evaluation() {
  const { data, error, isPending } = useQuery(evaluationQuery);
  return (
    <div className="space-y-5">
      <header className="space-y-2" data-presenter-focus="evaluation-header">
        <h1>Evaluation</h1>
        <p className="max-w-3xl">
          Compare policies on the same inputs, with numerators, run details and
          the cases where each approach breaks.
        </p>
      </header>
      {isPending && <p role="status">Loading evaluation…</p>}
      {error && (
        <p role="alert" className="text-doubt">
          {error.message}
        </p>
      )}
      {data && <EvaluationResults data={data} />}
    </div>
  );
}
