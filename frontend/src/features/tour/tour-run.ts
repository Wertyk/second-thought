import type { QueryClient } from "@tanstack/react-query";
import {
  type ChatTurn,
  refreshChat,
  sendChatTurn,
  verifyLoyalty,
} from "@/features/chat/chat-data";
import { api, apiError } from "@/shared/api/client";
import {
  memoryKeys,
  purgeForgottenMemory,
  receiptByIdQuery,
  transcriptVersion,
} from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import type { Position } from "./tour-state";

const legacyStorageKey = "second-thought.tour";
const storageKey = "second-thought.tour.v2";
type TurnStep = 1 | 2;
type TurnRefs = { secondThought: string; baseline: string };
type Run = {
  id: string;
  turns: Partial<Record<TurnStep, TurnRefs>>;
  verified?: boolean;
  forget?: { receiptId: string; subject: string };
};

export function clearLegacyRun() {
  sessionStorage.removeItem(legacyStorageKey);
}

export function clearRun() {
  clearLegacyRun();
  sessionStorage.removeItem(storageKey);
}

export function readRun(id: string): Run {
  const saved = sessionStorage.getItem(storageKey);
  if (saved) {
    try {
      const run = JSON.parse(saved) as Run;
      if (run?.id === id && run.turns) return run;
    } catch {
      return { id, turns: {} };
    }
  }
  return { id, turns: {} };
}

function saveRun(run: Run) {
  sessionStorage.setItem(storageKey, JSON.stringify(run));
}

export function cachedTourTurn(
  client: QueryClient,
  subject: string,
  refs?: TurnRefs,
) {
  if (!refs) return;
  return client
    .getQueryData<ChatTurn[]>(memoryKeys.chatTurns(subject))
    ?.find(
      ({ answers }) =>
        answers.second_thought?.receipt.id === refs.secondThought &&
        answers.baseline?.receipt.id === refs.baseline,
    );
}

async function restoreTurn(
  client: QueryClient,
  refs: TurnRefs,
  suggestion: components["schemas"]["ChatSuggestion"],
): Promise<ChatTurn> {
  const recover = async (id: string) => {
    const receipt = await client.fetchQuery(receiptByIdQuery(id, true));
    if (
      receipt.type !== "reliance" ||
      receipt.transcript?.subject !== suggestion.subject ||
      receipt.transcript.message !== suggestion.text
    ) {
      throw new Error("The saved demo turn is unavailable.");
    }
    const { transcript, ...evidence } = receipt;
    return {
      reply: transcript.reply,
      now: transcript.recorded_at,
      decision: evidence.decision,
      receipt: evidence,
      graph_delta: {},
    };
  };
  const [thought, baseline] = await Promise.all([
    recover(refs.secondThought),
    recover(refs.baseline),
  ]).catch((cause: unknown) => {
    throw new Error("The saved demo turn is unavailable.", { cause });
  });
  return {
    message: suggestion.text,
    now: thought.now,
    answers: { second_thought: thought, baseline },
  };
}

async function savedForget(
  client: QueryClient,
  checkpoint: NonNullable<Run["forget"]>,
) {
  const receipt = await client
    .fetchQuery(receiptByIdQuery(checkpoint.receiptId))
    .catch((cause: unknown) => {
      throw new Error("The saved forget receipt is unavailable.", { cause });
    });
  if (receipt.type !== "forget" || receipt.subject !== checkpoint.subject) {
    throw new Error("The saved forget receipt is unavailable.");
  }
  return receipt;
}

export async function prepareTour(
  client: QueryClient,
  id: string,
  { step, beat }: Position,
  resume = false,
) {
  clearLegacyRun();
  const run = readRun(id);
  if (step === 3 && run.forget) {
    // The receipt lookup is scoped to the current sandbox. T3 can disappear
    // from metadata as soon as erasure succeeds.
    const receipt = await savedForget(client, run.forget);
    return { subject: receipt.subject, receiptId: receipt.id };
  }

  if (step > 3 && run.forget) return { subject: run.forget.subject };

  const meta = await client.fetchQuery(metaQuery);
  const suggestion = meta.suggestions?.find(
    (item) => item.id === `T${step <= 3 ? step : 1}`,
  );
  if (!suggestion) throw new Error("This demo turn is unavailable.");
  const { subject, text, channel } = suggestion;
  const key = memoryKeys.chatTurns(subject);
  const version = transcriptVersion(client, subject);
  const guard = () => {
    if (version !== transcriptVersion(client, subject))
      throw new Error("The saved demo turn is unavailable.");
  };

  if (step === 1 || step === 2) {
    const refs = run.turns[step];
    if (resume && !refs) throw new Error("The saved demo turn is unavailable.");
    const turn = refs
      ? await restoreTurn(client, refs, suggestion)
      : await sendChatTurn(subject, text, channel, meta.now);
    guard();
    if (!refs) {
      const secondThought = turn.answers.second_thought?.receipt.id;
      const baseline = turn.answers.baseline?.receipt.id;
      if (!secondThought || !baseline)
        throw new Error("The demo comparison is unavailable.");
      run.turns[step] = { secondThought, baseline };
      saveRun(run);
      await refreshChat(client, subject);
      guard();
    }
    client.setQueryData(key, [turn]);
    if (step === 2 && beat && !run.verified) {
      const receipt = turn.answers.second_thought?.receipt;
      if (
        receipt?.decision.kind !== "VERIFY" ||
        receipt.verification.chosen !== "lookup_loyalty"
      ) {
        throw new Error(
          "The demo receipt did not request loyalty verification.",
        );
      }
      const result = await verifyLoyalty(subject);
      if (result.status !== "verified") {
        throw new Error("The loyalty system could not verify the tier.");
      }
      guard();
      run.verified = true;
      saveRun(run);
      await refreshChat(client, subject);
      guard();
    }
    return { subject, turn };
  }

  if (step === 3) {
    const latest = client.getQueryData<ChatTurn[]>(key)?.at(-1);
    let preview =
      latest?.message === text
        ? latest.answers.second_thought?.forget_preview
        : undefined;
    if (!preview) {
      const turn = await sendChatTurn(subject, text, channel, meta.now);
      guard();
      preview = turn.answers.second_thought?.forget_preview;
      if (!preview)
        throw new Error("The demo did not return a forget preview.");
      client.setQueryData(key, [turn]);
      await refreshChat(client, subject);
      guard();
    }
    if (beat) {
      const { data, error } = await api.POST("/api/subjects/{id}/forget", {
        params: { path: { id: subject } },
        body: preview.request,
      });
      if (!data) throw apiError(error?.detail, "Could not forget this memory.");
      run.forget = { receiptId: data.receipt.id, subject };
      saveRun(run);
      await purgeForgottenMemory(client, subject);
      client.setQueryData(
        receiptByIdQuery(data.receipt.id).queryKey,
        data.receipt,
      );
      return { subject, receiptId: data.receipt.id };
    }
  }

  return { subject };
}
