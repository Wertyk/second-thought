import {
  type QueryClient,
  queryOptions,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, apiError } from "@/shared/api/client";
import {
  beliefQuery,
  calibrationQuery,
  memoryKeys,
  receiptByIdQuery,
  refreshMemory,
} from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import { valueLabel } from "@/shared/lib/format";

type Schema = components["schemas"];
export type ChatTurn = {
  message: string;
  now: string | null;
  answers: Schema["ChatTurnResponse"];
};

export const loyaltyAttribute = "loyalty_tier";

export type EchoSource = { root: Schema["EvidenceRoot"]; value: string };

export function goldEchoSource(
  candidates: readonly Schema["Belief"][],
): EchoSource | undefined {
  for (const { value, state, roots, independent_roots } of candidates) {
    const root = roots[0];
    if (
      typeof value === "string" &&
      value.trim().toLowerCase() === "gold" &&
      (state === "UNSURE" || state === "LIKELY") &&
      independent_roots === 1 &&
      roots.length === 1 &&
      root &&
      !root.verified
    ) {
      return { root, value };
    }
  }
}

const actionsQuery = (customer: string, agent: Schema["Agent"]) =>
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

type ChatCommand =
  | { kind: "turn"; text: string; channel: string }
  | { kind: "verify" }
  | ({ kind: "echo" } & EchoSource);

const emptyTurns: ChatTurn[] = [];

export const chatTurnsKey = (customer: string) => ["chat-turns", customer];

export async function sendChatTurn(
  customer: string,
  text: string,
  channel: string,
  now: string | null,
): Promise<ChatTurn> {
  const { data, error } = await api.POST("/api/chat/turn", {
    body: {
      subject: customer,
      text,
      channel,
      agents: ["baseline", "second_thought"],
    },
  });
  if (!data) throw apiError(error?.detail, "Could not send this message.");
  return { message: text, answers: data, now };
}

export async function verifyLoyalty(customer: string) {
  const { data, error } = await api.POST("/api/verify/{tool}", {
    params: { path: { tool: "lookup_loyalty" } },
    body: { subject: customer, attribute: loyaltyAttribute },
  });
  if (!data) throw apiError(error?.detail, "Could not verify loyalty.");
  return data;
}

export function whySearch(answer: Schema["TurnResult"]) {
  return {
    beliefs: [
      ...new Set([
        ...answer.receipt.relied_on.map(({ attribute }) => attribute),
        ...(answer.graph_delta.stale_marks ?? []),
        ...(answer.graph_delta.changed_beliefs ?? []).map(
          ({ attribute }) => attribute,
        ),
      ]),
    ],
    receipt: answer.receipt.id,
  };
}

export async function refreshChat(client: QueryClient, customer: string) {
  await Promise.all([
    client.invalidateQueries({ queryKey: memoryKeys.actions(customer) }),
    client.invalidateQueries({ queryKey: memoryKeys.beliefs(customer) }),
    client.invalidateQueries({ queryKey: memoryKeys.inspector(customer) }),
    client.invalidateQueries({ queryKey: metaQuery.queryKey }),
  ]);
}

export function useChat(customer: string) {
  const client = useQueryClient();
  const meta = useQuery(metaQuery);
  const knownCustomer =
    meta.data?.customers.some(({ id }) => id === customer) ?? false;
  const transcriptKey = chatTurnsKey(customer);
  // Retain the transcript when following a Why? link and returning to the chat.
  const { data: turns = emptyTurns } = useQuery({
    queryKey: transcriptKey,
    queryFn: skipToken,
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
    ...beliefQuery(customer, loyaltyAttribute),
    select: (data) => data.candidates,
    enabled: knownCustomer && usedLoyalty,
  });
  const command = useMutation({
    mutationFn: async (operation: ChatCommand) => {
      switch (operation.kind) {
        case "turn": {
          const turn = await sendChatTurn(
            customer,
            operation.text,
            operation.channel,
            meta.data?.now ?? null,
          );
          client.setQueryData<ChatTurn[]>(transcriptKey, (previous = []) => [
            ...previous,
            turn,
          ]);
          return null;
        }
        case "verify": {
          const data = await verifyLoyalty(customer);
          if (data.status === "timeout") return "The loyalty system timed out.";
          if (data.status === "not_found")
            return "The loyalty system found no record.";
          return data.record
            ? `Loyalty system confirmed ${valueLabel(data.record.value)}.`
            : "Loyalty verification completed.";
        }
        case "echo": {
          const batchId = crypto.randomUUID();
          const { root, value } = operation;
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
                  fields: { [loyaltyAttribute]: value },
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
    onSettled: () => refreshChat(client, customer),
  });

  const forget = useMutation({
    mutationFn: async (request: Schema["ForgetRequest"]) => {
      const { data, error } = await api.POST("/api/subjects/{id}/forget", {
        params: { path: { id: customer } },
        body: request,
      });
      if (!data) throw apiError(error?.detail, "Could not forget this memory.");
      return data.receipt;
    },
    onSuccess: async (receipt) => {
      // Earlier turns may include the erased values or their supporting evidence.
      client.setQueryData<ChatTurn[]>(transcriptKey, []);
      client.setQueryData(receiptByIdQuery(receipt.id).queryKey, receipt);
      await Promise.all([
        refreshMemory(client, customer),
        client.invalidateQueries({ queryKey: metaQuery.queryKey }),
        client.invalidateQueries({ queryKey: calibrationQuery.queryKey }),
      ]);
    },
  });

  function cancelForget() {
    forget.reset();
    if (!latest?.answers.second_thought?.forget_preview) return;
    client.setQueryData<ChatTurn[]>(transcriptKey, (previous) =>
      previous?.map((turn) => {
        const answer = turn.answers.second_thought;
        if (turn !== latest || !answer) return turn;
        return {
          ...turn,
          answers: {
            ...turn.answers,
            second_thought: { ...answer, forget_preview: null },
          },
        };
      }),
    );
  }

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
    forget,
    cancelForget,
  };
}
