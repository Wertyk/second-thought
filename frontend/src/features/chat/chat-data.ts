import {
  type QueryClient,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, apiError } from "@/shared/api/client";
import {
  actionsQuery,
  beliefQuery,
  calibrationQuery,
  memoryKeys,
  purgeForgottenMemory,
  receiptByIdQuery,
  transcriptVersion,
} from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import { valueLabel } from "@/shared/lib/format";

type Schema = components["schemas"];
export type ScopeRefs = Pick<
  Schema["ChatTurnRequest"],
  "account_ref" | "household_ref"
>;

export type ChatTurn = {
  message: string;
  now: string | null;
  answers: Schema["ChatTurnResponse"];
  channel?: string;
  refs?: ScopeRefs;
};

export type ScopePrompt = {
  kind: "account" | "household";
  refs: NonNullable<Schema["TurnResult"]["scope_options"]>;
  text: string;
  channel: string;
  priorRefs?: ScopeRefs;
};

export function scopePrompt(turn?: ChatTurn): ScopePrompt | undefined {
  const answer = turn?.answers.second_thought;
  const reason = answer?.decision.reason_code;
  if (!turn?.channel || !answer?.scope_options?.length) return;
  if (
    reason !== "account_scope_required" &&
    reason !== "household_scope_required"
  )
    return;
  return {
    kind: reason === "account_scope_required" ? "account" : "household",
    refs: answer.scope_options,
    text: turn.message,
    channel: turn.channel,
    priorRefs: turn.refs,
  };
}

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

type ChatCommand =
  | { kind: "turn"; text: string; channel: string; refs?: ScopeRefs }
  | { kind: "verify" }
  | ({ kind: "echo" } & EchoSource);

const emptyTurns: ChatTurn[] = [];

export const chatTurnsKey = memoryKeys.chatTurns;

export async function sendChatTurn(
  customer: string,
  text: string,
  channel: string,
  now: string | null,
  refs?: ScopeRefs,
): Promise<ChatTurn> {
  const { data, error } = await api.POST("/api/chat/turn", {
    body: {
      subject: customer,
      text,
      channel,
      agents: ["baseline", "second_thought"],
      ...refs,
    },
  });
  if (!data) throw apiError(error?.detail, "Could not send this message.");
  return { message: text, answers: data, now, channel, refs };
}

export async function verifyLoyalty(
  customer: string,
  accountRef?: string | null,
) {
  const { data, error } = await api.POST("/api/verify/{tool}", {
    params: { path: { tool: "lookup_loyalty" } },
    body: {
      subject: customer,
      attribute: loyaltyAttribute,
      ...(accountRef ? { account_ref: accountRef } : {}),
    },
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
  const loyaltyReceipt = latest?.answers.second_thought?.receipt;
  const usedLoyalty =
    loyaltyReceipt?.verification.chosen === "lookup_loyalty" ||
    (loyaltyReceipt?.relied_on.some(
      ({ attribute }) => attribute === loyaltyAttribute,
    ) ??
      false);
  const selectedAccount = latest?.refs?.account_ref;
  const loyaltyAccount =
    selectedAccount === undefined
      ? loyaltyReceipt?.relied_on.find(
          ({ attribute }) => attribute === loyaltyAttribute,
        )?.scope_ref
      : selectedAccount;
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
    select: (data) =>
      data.candidates.filter(
        ({ scope_ref }) => (scope_ref ?? null) === (loyaltyAccount ?? null),
      ),
    enabled: knownCustomer && usedLoyalty,
  });
  const command = useMutation({
    mutationFn: async (operation: ChatCommand) => {
      switch (operation.kind) {
        case "turn": {
          const version = transcriptVersion(client, customer);
          const turn = await sendChatTurn(
            customer,
            operation.text,
            operation.channel,
            meta.data?.now ?? null,
            operation.refs,
          );
          if (version !== transcriptVersion(client, customer)) return null;
          client.setQueryData<ChatTurn[]>(transcriptKey, (previous = []) => [
            ...previous,
            turn,
          ]);
          return null;
        }
        case "verify": {
          const data = await verifyLoyalty(customer, loyaltyAccount);
          if (data.status === "timeout") return "The loyalty system timed out.";
          if (data.status === "not_found")
            return "The loyalty system found no record.";
          return data.record
            ? `Loyalty system confirmed ${valueLabel(data.record.value, data.record.attribute)}.`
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
                  ...(loyaltyAccount && {
                    meta: { scope: { kind: "account", ref: loyaltyAccount } },
                  }),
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
      await Promise.all([
        purgeForgottenMemory(client, customer),
        client.invalidateQueries({ queryKey: calibrationQuery.queryKey }),
      ]);
      client.setQueryData(receiptByIdQuery(receipt.id).queryKey, receipt);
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
