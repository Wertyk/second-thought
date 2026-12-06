import { type QueryClient, queryOptions } from "@tanstack/react-query";
import { api, apiError } from "./client";
import { metaQuery } from "./meta";
import type { components } from "./schema";

export const memoryKeys = {
  inspector: (customer: string) => ["inspector", customer] as const,
  beliefs: (customer: string) => ["belief", customer] as const,
  actions: (customer: string) => ["actions", customer] as const,
  receipts: (customer: string) => ["receipts", customer] as const,
  receipt: ["receipt"] as const,
  chatTurns: (customer: string) => ["chat-turns", customer] as const,
  graph: (customer: string) => ["graph", customer] as const,
};

export const actionsQuery = (
  customer: string,
  agent: components["schemas"]["Agent"],
) =>
  queryOptions({
    queryKey: [...memoryKeys.actions(customer), agent],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/subjects/{id}/actions", {
        params: { path: { id: customer }, query: { agent } },
        signal,
      });
      if (!data) throw apiError(error?.detail, "Could not load actions.");
      return data.actions;
    },
  });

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

export const receiptByIdQuery = (id: string, includeTranscript = false) =>
  queryOptions({
    queryKey: includeTranscript
      ? [...memoryKeys.receipt, id, "transcript"]
      : [...memoryKeys.receipt, id],
    staleTime: 0,
    gcTime: includeTranscript ? 0 : undefined,
    retry: false,
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/receipts/{id}", {
        params: {
          path: { id },
          query: includeTranscript ? { include_transcript: true } : undefined,
        },
        cache: "no-store",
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

const transcriptVersions = new WeakMap<QueryClient, Map<string, number>>();

export function transcriptVersion(client: QueryClient, customer: string) {
  return transcriptVersions.get(client)?.get(customer) ?? 0;
}

export async function purgeForgottenMemory(
  client: QueryClient,
  customer: string,
) {
  const versions = transcriptVersions.get(client) ?? new Map<string, number>();
  versions.set(customer, transcriptVersion(client, customer) + 1);
  transcriptVersions.set(client, versions);

  // Chat receipts can carry erased evidence in their initial data.
  client.removeQueries({ queryKey: memoryKeys.receipts(customer) });
  client.removeQueries({ queryKey: memoryKeys.receipt });

  await Promise.all(
    [
      memoryKeys.chatTurns(customer),
      memoryKeys.inspector(customer),
      memoryKeys.beliefs(customer),
      memoryKeys.actions(customer),
      memoryKeys.graph(customer),
      metaQuery.queryKey,
    ].map((queryKey) => client.resetQueries({ queryKey })),
  );
}
