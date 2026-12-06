// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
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
