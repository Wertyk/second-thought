import type { QueryClient } from "@tanstack/react-query";
import {
  type ChatTurn,
  chatTurnsKey,
  refreshChat,
  sendChatTurn,
  verifyLoyalty,
} from "@/features/chat/chat-data";
import { api, apiError } from "@/shared/api/client";
import { receiptByIdQuery, refreshMemory } from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";
import type { Position } from "./tour-state";

const storageKey = "second-thought.tour";
type TurnStep = 1 | 2;
type Run = {
  id: string;
  turns: Partial<Record<TurnStep, ChatTurn>>;
  verified?: boolean;
  forgetPreview?: components["schemas"]["ForgetPreview"];
  receiptId?: string;
};

export function clearRun() {
  sessionStorage.removeItem(storageKey);
}

export function readRun(id: string): Run {
  const saved = sessionStorage.getItem(storageKey);
  const run: Run | null = saved ? JSON.parse(saved) : null;
  return run?.id === id ? run : { id, turns: {} };
}

function saveRun(run: Run) {
  sessionStorage.setItem(storageKey, JSON.stringify(run));
}

export async function prepareTour(
  client: QueryClient,
  id: string,
  { step, beat }: Position,
) {
  const run = readRun(id);
  const meta = await client.fetchQuery(metaQuery);
  const suggestion = meta.suggestions?.find(
    (item) => item.id === `T${step <= 3 ? step : 1}`,
  );
  if (!suggestion) throw new Error("This demo turn is unavailable.");
  const { subject, text, channel } = suggestion;

  if (step === 1 || step === 2) {
    let turn = run.turns[step];
    if (!turn) {
      turn = await sendChatTurn(subject, text, channel, meta.now);
      run.turns[step] = turn;
      saveRun(run);
      await refreshChat(client, subject);
    }
    client.setQueryData(chatTurnsKey(subject), [turn]);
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
      run.verified = true;
      saveRun(run);
      await refreshChat(client, subject);
    }
  }

  if (step === 3 && !run.receiptId) {
    if (!run.forgetPreview) {
      const turn = await sendChatTurn(subject, text, channel, meta.now);
      const preview = turn.answers.second_thought?.forget_preview;
      if (!preview)
        throw new Error("The demo did not return a forget preview.");
      run.forgetPreview = preview;
      // Checkpoint the preview counts and IDs. The chat text stays in memory only.
      saveRun(run);
      client.setQueryData(chatTurnsKey(subject), [turn]);
      await refreshChat(client, subject);
    }
    if (beat) {
      const { data, error } = await api.POST("/api/subjects/{id}/forget", {
        params: { path: { id: subject } },
        body: run.forgetPreview.request,
      });
      if (!data) throw apiError(error?.detail, "Could not forget this memory.");
      run.receiptId = data.receipt.id;
      delete run.forgetPreview;
      saveRun(run);
      client.setQueryData(chatTurnsKey(subject), []);
      client.setQueryData(
        receiptByIdQuery(data.receipt.id).queryKey,
        data.receipt,
      );
      await refreshMemory(client, subject);
    }
  }

  return { run, subject };
}
