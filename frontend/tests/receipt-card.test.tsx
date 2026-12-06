// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { ReceiptCard } from "@/features/receipt-card/receipt-card";
import type { components } from "@/shared/api/schema";

type Schema = components["schemas"];

const belief: Schema["ReliedOn"] = {
  attribute: "loyalty_tier",
  value: "Gold",
  state: "UNSURE",
  b: 0.25,
  d: 0.11,
  u: 0.64,
  a: 0.25,
  p: 0.41,
  mentions: 5,
  independent_roots: 1,
  roots: [
    {
      id: "root-1",
      who: "customer",
      channel: "email",
      kind: "statement",
      basis: "stated",
      observed_at: "2026-11-28T09:00:00+03:00",
      verified: false,
      weight: 0.25,
      event_id: "E13",
    },
  ],
  freshness: { age_days: 0, half_life_days: 90 },
  flags: [],
  purpose_ok: true,
  would_change_my_mind: ["Check the loyalty system."],
  gate: {
    action: "refund.instant_no_photo",
    p_min: 0.9,
    max_u: 0.15,
    forbidden_states: ["STALE"],
    required_root_kinds: ["sor", "verify"],
    met: false,
  },
};

const receipt: Schema["RelianceReceipt"] = {
  id: "T-1",
  type: "reliance",
  decision: {
    kind: "VERIFY",
    action: "refund.instant_no_photo",
    reason_code: "verified_tier_required",
  },
  relied_on: [belief],
  premise_checks: [],
  branches: [
    { assignment: { loyalty_tier: "Gold" }, outcome: "instant_refund" },
    { assignment: { loyalty_tier: "Silver" }, outcome: "photo_required" },
  ],
  outcome_invariant: false,
  verification: {
    chosen: "lookup_loyalty",
    cost: 0.1,
    rejected: [{ option: "lookup_crm", reason: "CRM copied the email." }],
  },
  excluded: { revoked: 0, restricted: 0 },
  llm: [
    {
      prompt: "understand_turn@v1",
      hash: "test-1",
      mode: "replay",
      fallback: false,
      latency_ms: 178,
      cost_usd: 0.002,
    },
    {
      prompt: "phrase_answer@v1",
      hash: "test-2",
      mode: "offline",
      fallback: true,
      latency_ms: 12,
      cost_usd: 0,
    },
  ],
};

const now = "2026-12-06T09:00:00+03:00";
afterEach(cleanup);

test("shows reliance, decision thresholds, freshness, alternatives and turn usage", () => {
  render(
    <ReceiptCard
      receipt={receipt}
      now={now}
      why={<a href="/graph/test">Why?</a>}
    />,
  );
  const region = within(
    screen.getByRole("region", { name: "Reliance receipt" }),
  );
  expect(region.getByTestId("gate-decision-line").textContent).toBe(
    "VERIFY · Refund instant no photo needs 90%",
  );
  expect(region.getByText(/Needs ≥ 90% and ≤ 15% unknown/).textContent).toBe(
    "Needs ≥ 90% and ≤ 15% unknown · has 41% / 64% → not met",
  );
  expect(region.getByTestId("projected-probability").textContent).toBe("41%");
  for (const text of [
    "VERIFY",
    "Verified tier required",
    "Needs evidence from a system of record or a verification.",
    "UNSURE",
    "Gold",
    "5 mentions · 1 independent root",
    "Unverified",
    "8 days ago",
    "Email · E13 · unverified",
    "What would change my mind",
    "Check the loyalty system.",
  ]) {
    expect(region.getByText(text)).toBeDefined();
  }
  expect(region.getByRole("link", { name: "Why?" })).toBeDefined();
  const branches = region.getByText("Branches and verification");
  fireEvent.click(branches);
  expect(branches.parentElement?.hasAttribute("open")).toBe(true);
  for (const text of [
    "Loyalty tier: Gold → Instant refund",
    "Loyalty tier: Silver → Photo required",
    "Lookup loyalty",
    /Rejected Lookup crm.*CRM copied the email/,
  ]) {
    expect(region.getByText(text)).toBeDefined();
  }
  const usage = region.getByText("2 model calls · 190 ms · $0.002");
  fireEvent.click(usage);
  expect(usage.parentElement?.hasAttribute("open")).toBe(true);
  expect(
    region.getByText(/phrase_answer@v1 · offline \(fallback\)/),
  ).toBeDefined();
});

test.each([
  ["KNOWN", "border-solid"],
  ["LIKELY", "border-double"],
  ["UNSURE", "border-dotted"],
  ["CONTESTED", "border-dashed"],
  ["STALE", "border-dashed"],
  ["SUPERSEDED", "border-double"],
  ["REVOKED", "border-solid"],
] as const)(
  "identifies the %s belief with a label, %s and an icon",
  (state, border) => {
    render(
      <ReceiptCard
        receipt={{ ...receipt, relied_on: [{ ...belief, state }] }}
        now={now}
      />,
    );
    const pill = screen.getByText(state);
    expect(pill.classList.contains(border)).toBe(true);
    expect(pill.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  },
);

test.each([
  "ACT",
  "ACT_DESPITE_DOUBT",
  "ASK",
  "VERIFY",
  "ESCALATE",
  "REFUSE_PURPOSE",
] as const)(
  "renders a %s decision when threshold metadata is absent",
  (kind) => {
    render(
      <ReceiptCard
        receipt={{
          ...receipt,
          relied_on: [{ ...belief, gate: null }],
          decision: { ...receipt.decision, kind },
        }}
        now={now}
      />,
    );
    expect(screen.getByText(kind.replaceAll("_", " "))).toBeDefined();
    expect(screen.queryByText(/needs 90%/)).toBeNull();
    expect(screen.queryByText("Gate thresholds unavailable")).toBeNull();
  },
);
