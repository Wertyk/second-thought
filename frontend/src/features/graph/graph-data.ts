import { keepPreviousData, queryOptions } from "@tanstack/react-query";
import { api, apiError } from "@/shared/api/client";
import { memoryKeys } from "@/shared/api/memory-queries";

export type Snapshot = { valid_at: string; tx_at: string };

export const graphQuery = (customer: string, snapshot?: Snapshot) =>
  queryOptions({
    queryKey: [...memoryKeys.graph(customer), "snapshot", snapshot],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/subjects/{id}/graph", {
        params: { path: { id: customer }, query: snapshot },
        signal,
      });
      if (!data) throw apiError(error?.detail, "Could not load the graph.");
      return data;
    },
  });

export const asOfQuery = (
  customer: string,
  attribute: string,
  snapshot?: Snapshot,
) =>
  queryOptions({
    queryKey: [...memoryKeys.graph(customer), "asof", attribute, snapshot],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/subjects/{id}/asof", {
        params: { path: { id: customer }, query: { attribute, ...snapshot } },
        signal,
      });
      if (!data)
        throw apiError(error?.detail, "Could not load the as-of belief.");
      return data;
    },
    placeholderData: keepPreviousData,
    enabled: Boolean(attribute),
  });
