import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { EvaluationResults } from "@/features/evaluation/evaluation-results";
import { api, apiError } from "@/shared/api/client";

export const Route = createFileRoute("/eval")({
  component: Evaluation,
});

function Evaluation() {
  const { data, error, isPending } = useQuery({
    queryKey: ["eval", "results"],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/eval/results", { signal });
      if (!data)
        throw apiError(error?.detail, "Could not load evaluation results.");
      return data;
    },
  });
  return (
    <div className="space-y-4">
      <h1>Evaluation</h1>
      {isPending && <p role="status">Loading evaluation…</p>}
      {error && (
        <p role="alert" className="text-red-800">
          {error.message}
        </p>
      )}
      {data && <EvaluationResults data={data} />}
    </div>
  );
}
