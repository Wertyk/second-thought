import {
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api } from "@/shared/api/client";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import { valueLabel } from "@/shared/lib/format";

type Schema = components["schemas"];
type Turn = {
  message: string;
  now: string | null;
  answers: Schema["ChatTurnResponse"];
};

export const loyaltyAttribute = "loyalty_tier";

function apiError(detail: unknown, fallback: string) {
  return new Error(typeof detail === "string" ? detail : fallback);
}

const actionLogKey = (customer: string) => ["actions", customer] as const;

const actionsQuery = (customer: string, agent: Schema["Agent"]) =>
  queryOptions({
    queryKey: [...actionLogKey(customer), agent],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/subjects/{id}/actions", {
        params: { path: { id: customer }, query: { agent } },
        signal,
      });
      if (!data) throw apiError(error?.detail, "Could not load actions.");
      return data.actions;
    },
  });

const loyaltyQuery = (customer: string) =>
  queryOptions({
    queryKey: ["belief", customer, loyaltyAttribute],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET(
        "/api/subjects/{id}/beliefs/{attr}",
        {
          params: { path: { id: customer, attr: loyaltyAttribute } },
          signal,
        },
      );
      if (!data)
        throw apiError(error?.detail, "Could not load loyalty evidence.");
      return data.candidates;
    },
  });

type ChatCommand =
  | { kind: "turn"; text: string; channel: string }
  | { kind: "verify" }
  | { kind: "echo"; root: Schema["EvidenceRoot"] };

const emptyTurns: Turn[] = [];

export function useChat(customer: string) {
  const client = useQueryClient();
  const meta = useQuery(metaQuery);
  const knownCustomer =
    meta.data?.customers.some(({ id }) => id === customer) ?? false;
  const transcriptKey = ["chat-turns", customer];
  // Retain the transcript when following a Why? link and returning to the chat.
  const { data: turns } = useQuery({
    queryKey: transcriptKey,
    enabled: false,
    initialData: emptyTurns,
  });
  const latest = turns.at(-1);
  const usedLoyalty =
    latest?.answers.second_thought?.receipt.relied_on.some(
      ({ attribute }) => attribute === loyaltyAttribute,
    ) ?? false;
  const baselineActions = useQuery({
    ...actionsQuery(customer, "baseline"),
    enabled: knownCustomer,
  });
  const secondThoughtActions = useQuery({
    ...actionsQuery(customer, "second_thought"),
    enabled: knownCustomer,
  });
  const loyalty = useQuery({
    ...loyaltyQuery(customer),
    enabled: knownCustomer && usedLoyalty,
  });
  const command = useMutation({
    mutationFn: async (operation: ChatCommand) => {
      switch (operation.kind) {
        case "turn": {
          const { data, error } = await api.POST("/api/chat/turn", {
            body: {
              subject: customer,
              text: operation.text,
              channel: operation.channel,
              agents: ["baseline", "second_thought"],
              purpose: "support",
            },
            // The wire contract defaults purpose when omitted. Preserve that
            // distinction for the engine even though generated types require it.
            bodySerializer: ({ purpose: _purpose, ...body }) =>
              JSON.stringify(body),
          });
          if (!data)
            throw apiError(error?.detail, "Could not send this message.");
          client.setQueryData<Turn[]>(transcriptKey, (previous = []) => [
            ...previous,
            {
              message: operation.text,
              answers: data,
              now: meta.data?.now ?? null,
            },
          ]);
          return null;
        }
        case "verify": {
          const { data, error } = await api.POST("/api/verify/{tool}", {
            params: { path: { tool: "lookup_loyalty" } },
            body: { subject: customer, attribute: loyaltyAttribute },
          });
          if (!data) throw apiError(error?.detail, "Could not verify loyalty.");
          if (data.status === "timeout") return "The loyalty system timed out.";
          if (data.status === "not_found")
            return "The loyalty system found no record.";
          return data.record
            ? `Loyalty system confirmed ${valueLabel(data.record.value)}.`
            : "Loyalty verification completed.";
        }
        case "echo": {
          const batchId = crypto.randomUUID();
          const { root } = operation;
          const { data, error } = await api.POST("/api/events/batch", {
            body: {
              events: Array.from(
                { length: 10 },
                (_, index): Schema["EventRequest"] => ({
                  subject: customer,
                  channel: root.channel,
                  who: root.who,
                  observed_at: root.observed_at,
                  verification: "none",
                  verified: false,
                  fields: { [loyaltyAttribute]: "Gold" },
                  derived_from: [root.event_id],
                  purposes: ["support"],
                  idempotency_key: `${batchId}:${index}`,
                }),
              ),
            },
          });
          if (!data)
            throw apiError(error?.detail, "Could not add the echo copies.");
          return data.blocked_count > 0
            ? `The ledger blocked ${data.blocked_count} echo copies.`
            : `${data.results.length} echo copies added.`;
        }
      }
    },
    onSettled: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: actionLogKey(customer) }),
        client.invalidateQueries({ queryKey: loyaltyQuery(customer).queryKey }),
        client.invalidateQueries({ queryKey: metaQuery.queryKey }),
      ]);
    },
  });

  return {
    meta,
    knownCustomer,
    turns,
    latest,
    baselineActions,
    secondThoughtActions,
    loyalty,
    usedLoyalty,
    command,
  };
}
