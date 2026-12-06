import {
  queryOptions,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { api, apiError } from "@/shared/api/client";
import {
  calibrationQuery,
  memoryKeys,
  refreshMemory,
} from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";

export const inspectorQuery = (customer: string) =>
  queryOptions({
    queryKey: memoryKeys.inspector(customer),
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/subjects/{id}/inspector", {
        params: { path: { id: customer } },
        signal,
      });
      if (!data) throw apiError(error?.detail, "Could not load memory.");
      return data;
    },
  });

export function useFeedback(customer: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({
      kind,
      attribute,
      value,
    }: {
      kind: "confirm" | "correct";
      attribute: string;
      value: components["schemas"]["JsonValue"];
    }) => {
      const path =
        kind === "confirm"
          ? "/api/subjects/{id}/beliefs/{attr}/confirm"
          : "/api/subjects/{id}/beliefs/{attr}/correct";
      const { data, error } = await api.POST(path, {
        params: { path: { id: customer, attr: attribute } },
        body: { value },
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
