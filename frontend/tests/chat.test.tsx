// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { AgentReply } from "@/features/chat/agent-reply";
import { Composer } from "@/features/chat/composer";
import { LoyaltyEvidence } from "@/features/chat/loyalty-evidence";
import type { components } from "@/shared/api/schema";

type Schema = components["schemas"];
const root: Schema["EvidenceRoot"] = {
  id: "self:synthetic",
  event_id: "E13",
  who: "synthetic",
  channel: "email",
  kind: "self",
  basis: "stated",
  observed_at: "2026-11-28T11:02:00Z",
  verified: false,
  weight: 0.366,
};
const gold: Schema["Belief"] = {
  id: "synthetic-gold",
  attribute: "loyalty_tier",
  category: "loyalty.tier",
  subject: "C-synthetic",
  state: "UNSURE",
  value: "gold",
  b: 0.3,
  d: 0.2,
  u: 0.5,
  a: 0.25,
  p: 0.425,
  mentions: 5,
  independent_roots: 1,
  roots: [root],
  freshness: { age_days: 7, half_life_days: 60 },
  flags: [],
  purpose_ok: true,
  purposes: ["support"],
  would_change_my_mind: [],
};

afterEach(cleanup);

test("enables Echo for normalized Gold and hands off its original value and unverified root", () => {
  const echo = vi.fn();
  const props = {
    now: null,
    pending: false,
    loading: false,
    verify: vi.fn(),
    echo,
  };
  const { rerender } = render(
    <LoyaltyEvidence {...props} candidates={[gold]} />,
  );
  const button = screen.getByRole<HTMLButtonElement>("button", {
    name: "Echo Gold 10×",
  });
  expect(button.disabled).toBe(false);
  fireEvent.click(button);
  expect(echo).toHaveBeenCalledExactlyOnceWith({ value: "gold", root });
  rerender(
    <LoyaltyEvidence
      {...props}
      candidates={[{ ...gold, roots: [{ ...root, verified: true }] }]}
    />,
  );
  expect(button.disabled).toBe(true);
});

const clarification = "Should I send your order to the address on file?";
const event: Schema["Event"] = {
  id: "E-test-move",
  subject: gold.subject,
  channel: "voice",
  who: "synthetic",
  observed_at: "2026-11-21T16:40:00+03:00",
  recorded_at: "2026-11-22T13:00:00+03:00",
  status: "recorded",
  verified: true,
  purposes: ["fulfilment"],
};
const turn: Schema["TurnResult"] = {
  decision: {
    kind: "ASK",
    action: "ship_order",
    reason_code: "needs_confirmation",
  },
  reply: clarification,
  graph_delta: {},
  receipt: {
    id: "turn-synthetic",
    type: "reliance",
    decision: {
      kind: "ASK",
      action: "ship_order",
      reason_code: "needs_confirmation",
    },
    relied_on: [
      {
        ...gold,
        attribute: "delivery_address",
        state: "STALE",
        flags: [
          {
            code: "invalidation",
            event_id: event.id,
            reason: "Announced move",
          },
        ],
      },
    ],
    premise_checks: [],
    branches: [],
    verification: { chosen: null, cost: null, rejected: [] },
    outcome_invariant: false,
    excluded: { revoked: 0, restricted: 0 },
    llm: [],
  },
};

function renderReply(answer: Schema["TurnResult"], baseline = false) {
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  client.setQueryData(["inspector", gold.subject], { events: [event] });
  return render(
    <QueryClientProvider client={client}>
      <AgentReply
        answer={answer}
        baseline={baseline}
        customer={gold.subject}
        now="2026-12-06T09:00:00+03:00"
      />
    </QueryClientProvider>,
  );
}

test.each(["STALE", "UNSURE", "CONTESTED"] as const)(
  "shows receipt evidence for %s without rewriting the clarification",
  (state) => {
    renderReply({
      ...turn,
      receipt: {
        ...turn.receipt,
        relied_on: [{ ...gold, ...turn.receipt.relied_on[0], state }],
      },
    });
    const banner = screen
      .getByText("I might be wrong", { selector: "mark" })
      .closest("p");
    expect(banner?.textContent).toBe(
      `I might be wrong Delivery address is ${state} since Voice E-test-move · Nov 21`,
    );
    expect(screen.getByText(clarification, { exact: true }).textContent).toBe(
      turn.reply,
    );
  },
);

test("shows at most one doubt phrase and skips banners for ACT, known evidence and the baseline", () => {
  const explicit = "I might be wrong. Should I check?";
  const { unmount } = renderReply({ ...turn, reply: explicit });
  const marks = screen.getAllByText("I might be wrong", { selector: "mark" });
  expect(marks).toHaveLength(1);
  expect(marks[0]?.closest("p")?.textContent).toBe(explicit);
  unmount();
  const cases: [Schema["TurnResult"], boolean][] = [
    [{ ...turn, decision: { ...turn.decision, kind: "ACT" } }, false],
    [
      {
        ...turn,
        receipt: { ...turn.receipt, relied_on: [{ ...gold, state: "KNOWN" }] },
      },
      false,
    ],
    [turn, true],
  ];
  for (const [answer, baseline] of cases) {
    const { unmount: remove } = renderReply(answer, baseline);
    expect(screen.queryByText("I might be wrong")).toBeNull();
    expect(screen.getByText(clarification, { exact: true })).toBeDefined();
    remove();
  }
});

test.each(["account", "household"] as const)(
  "sends the chosen %s reference on the original request",
  async (kind) => {
    const send = vi.fn(async () => {});
    render(
      <Composer
        customerName="Synthetic"
        suggestions={[]}
        pending={false}
        send={send}
        scopePrompt={{
          kind,
          refs: ["north", "south"],
          text: "Use my saved details.",
          channel: "whatsapp",
        }}
      />,
    );

    const option = screen.getByRole<HTMLOptionElement>("option", {
      name: "north",
    });
    fireEvent.change(screen.getByRole("combobox", { name: `Choose ${kind}` }), {
      target: { value: option.value },
    });
    fireEvent.click(screen.getByRole("button", { name: "Use reference" }));
    expect(send).toHaveBeenCalledExactlyOnceWith(
      "Use my saved details.",
      "whatsapp",
      { [`${kind}_ref`]: "north" },
    );
  },
);

test("sends an explicit default account on the original request", () => {
  const send = vi.fn(async () => {});
  render(
    <Composer
      customerName="Synthetic"
      suggestions={[]}
      pending={false}
      send={send}
      scopePrompt={{
        kind: "account",
        refs: [null, "north"],
        text: "Use my saved details.",
        channel: "whatsapp",
        priorRefs: { household_ref: "family" },
      }}
    />,
  );

  const button = screen.getByRole<HTMLButtonElement>("button", {
    name: "Use reference",
  });
  expect(button.disabled).toBe(true);
  const option = screen.getByRole<HTMLOptionElement>("option", {
    name: "Default account",
  });
  fireEvent.change(screen.getByRole("combobox", { name: "Choose account" }), {
    target: { value: option.value },
  });
  expect(button.disabled).toBe(false);
  fireEvent.click(button);
  expect(send).toHaveBeenCalledExactlyOnceWith(
    "Use my saved details.",
    "whatsapp",
    { account_ref: null, household_ref: "family" },
  );
});
