import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, apiError } from "@/shared/api/client";
import { calibrationQuery, refreshMemory } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";

export function useFeedback(customer: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({
      kind,
      attribute,
      beliefId,
      value,
    }: {
      kind: "confirm" | "correct";
      attribute: string;
      beliefId: string;
      value: components["schemas"]["JsonValue"];
    }) => {
      const path =
        kind === "confirm"
          ? "/api/subjects/{id}/beliefs/{attr}/confirm"
          : "/api/subjects/{id}/beliefs/{attr}/correct";
      const { data, error } = await api.POST(path, {
        params: { path: { id: customer, attr: attribute } },
        body: { belief_id: beliefId, value },
      });
      if (!data) throw apiError(error?.detail, "Could not save your feedback.");
      return data;
    },
    onSuccess: async () => {
      await Promise.all([
        refreshMemory(client, customer),
        client
          .invalidateQueries({
            queryKey: calibrationQuery.queryKey,
            refetchType: "none",
          })
          .then(() => client.prefetchQuery(calibrationQuery)),
      ]);
    },
  });
}
