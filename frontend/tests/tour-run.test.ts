// @vitest-environment jsdom

import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, test, vi } from "vitest";
import { prepareTour } from "@/features/tour/tour-run";
import { memoryKeys } from "@/shared/api/memory-queries";

const { fetchTour } = vi.hoisted(() => ({
  fetchTour: vi.fn<(request: Request) => Promise<Response>>(),
}));

vi.mock("@/shared/api/client", async (importOriginal) => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    ...(await importOriginal<typeof import("@/shared/api/client")>()),
    api: createClient({ baseUrl: "https://tour.test", fetch: fetchTour }),
  };
});

const subject = "C-synthetic";
const now = "2026-12-06T09:00:00+03:00";

afterEach(() => {
  sessionStorage.clear();
  fetchTour.mockReset();
});

test("stores only opaque tour references and refuses to restore an erased reply", async () => {
  const sentinel = "synthetic-tier-sentinel";
  const suggestion = {
    id: "T2",
    subject,
    text: "Synthetic refund",
    channel: "whatsapp",
  };
  const makeAnswer = (id: string) => ({
    reply: sentinel,
    receipt: { id, type: "reliance", relied_on: [{ value: sentinel }] },
  });
  const second_thought = makeAnswer("T-verified");
  const baseline = makeAnswer("T-naive");
  let erased = false;
  let submissions = 0;
  fetchTour.mockImplementation(async (request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/meta")
      return Response.json({ now, suggestions: [suggestion] });
    if (path === "/api/chat/turn") {
      submissions += 1;
      return Response.json({ second_thought, baseline });
    }
    const answer = [second_thought, baseline].find(
      ({ receipt }) => path === `/api/receipts/${receipt.id}`,
    );
    if (answer && !erased) {
      return Response.json({
        ...answer.receipt,
        transcript: {
          subject,
          message: suggestion.text,
          reply: sentinel,
          recorded_at: now,
        },
      });
    }
    return Response.json({ detail: "Not found" }, { status: 404 });
  });
  const run = "synthetic-run";
  sessionStorage.setItem(
    "second-thought.tour",
    JSON.stringify({ id: run, turns: { 2: second_thought } }),
  );
  const client = new QueryClient();
  await prepareTour(client, run, { step: 2 });
  const stored = JSON.stringify({ ...sessionStorage });
  expect(stored).toContain(second_thought.receipt.id);
  expect(stored).not.toContain(sentinel);
  expect(stored).not.toContain(suggestion.text);

  const reloaded = new QueryClient();
  const result = await prepareTour(reloaded, run, { step: 2 }, true);
  expect(result.turn?.answers.second_thought?.reply).toBe(sentinel);
  expect(submissions).toBe(1);

  erased = true;
  const afterErasure = new QueryClient();
  await expect(
    prepareTour(afterErasure, run, { step: 2 }, true),
  ).rejects.toThrow("The saved demo turn is unavailable.");
  expect(
    afterErasure.getQueryData(memoryKeys.chatTurns(subject)),
  ).toBeUndefined();
  expect(JSON.stringify({ ...sessionStorage })).not.toContain(sentinel);
});

test("opens a completed forget receipt even when the T3 suggestion disappears, and handles a missing sandbox receipt", async () => {
  const receipt = { type: "forget", id: "F-opaque", subject };
  const suggestion = {
    id: "T3",
    subject,
    text: "Synthetic disclosure to erase",
    channel: "whatsapp",
  };
  let forgotten = false;
  let reset = false;
  fetchTour.mockImplementation(async (request) => {
    switch (new URL(request.url).pathname) {
      case "/api/meta":
        return Response.json({
          now,
          suggestions: forgotten ? [] : [suggestion],
        });
      case "/api/chat/turn":
        return Response.json({
          second_thought: {
            forget_preview: {
              request: { kind: "fact", target: "health_condition" },
            },
          },
        });
      case `/api/subjects/${subject}/forget`:
        forgotten = true;
        return Response.json({ receipt });
      case `/api/receipts/${receipt.id}`:
        if (!reset) return Response.json(receipt);
        break;
    }
    return Response.json({ detail: "Not found" }, { status: 404 });
  });

  await prepareTour(new QueryClient(), "synthetic-run", { step: 3, beat: 1 });
  expect(forgotten).toBe(true);
  fetchTour.mockClear();
  await expect(
    prepareTour(new QueryClient(), "synthetic-run", { step: 3 }),
  ).resolves.toEqual({
    subject,
    receiptId: receipt.id,
  });
  expect(
    fetchTour.mock.calls.map(([request]) => new URL(request.url).pathname),
  ).toEqual([`/api/receipts/${receipt.id}`]);

  reset = true;
  await expect(
    prepareTour(new QueryClient(), "synthetic-run", { step: 3 }),
  ).rejects.toThrow("The saved forget receipt is unavailable.");
});
