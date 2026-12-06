import { type QueryClient, queryOptions } from "@tanstack/react-query";
import { api, apiError } from "./client";

export const memoryKeys = {
  inspector: (customer: string) => ["inspector", customer] as const,
  beliefs: (customer: string) => ["belief", customer] as const,
  actions: (customer: string) => ["actions", customer] as const,
  receipts: (customer: string) => ["receipts", customer] as const,
  graph: (customer: string) => ["graph", customer] as const,
};

export const beliefQuery = (customer: string, attribute: string) =>
  queryOptions({
    queryKey: [...memoryKeys.beliefs(customer), attribute],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET(
        "/api/subjects/{id}/beliefs/{attr}",
        {
          params: { path: { id: customer, attr: attribute } },
          signal,
        },
      );
      if (!data)
        throw apiError(error?.detail, "Could not load belief evidence.");
      return data;
    },
  });

export const receiptByIdQuery = (id: string) =>
  queryOptions({
    queryKey: ["receipt", id],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/receipts/{id}", {
        params: { path: { id } },
        signal,
      });
      if (!data) throw apiError(error?.detail, "Could not load the receipt.");
      return data;
    },
  });

export const receiptQuery = (customer: string, id: string) =>
  queryOptions({
    ...receiptByIdQuery(id),
    queryKey: [...memoryKeys.receipts(customer), id],
  });

export const calibrationQuery = queryOptions({
  queryKey: ["calibration"],
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET("/api/calibration", { signal });
    if (!data) throw apiError(error?.detail, "Could not load calibration.");
    return data;
  },
});

export async function refreshMemory(client: QueryClient, customer: string) {
  await Promise.all([
    client.invalidateQueries({ queryKey: memoryKeys.inspector(customer) }),
    client.invalidateQueries({ queryKey: memoryKeys.beliefs(customer) }),
    client.invalidateQueries({ queryKey: memoryKeys.actions(customer) }),
    client.resetQueries({ queryKey: memoryKeys.graph(customer) }),
    client.invalidateQueries({
      queryKey: memoryKeys.receipts(customer),
      refetchType: "all",
    }),
  ]);
}
