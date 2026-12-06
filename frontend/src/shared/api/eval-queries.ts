import { queryOptions } from "@tanstack/react-query";
import { api, apiError } from "./client";

export const evaluationQuery = queryOptions({
  queryKey: ["eval", "results"],
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET("/api/eval/results", { signal });
    if (!data)
      throw apiError(error?.detail, "Could not load evaluation results.");
    return data;
  },
});
