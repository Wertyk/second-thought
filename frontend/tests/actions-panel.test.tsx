// @vitest-environment jsdom

import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { ActionsPanel } from "@/features/actions-panel/actions-panel";
import type { components } from "@/shared/api/schema";

afterEach(cleanup);

test.each([
  ["ACTIVE", "border-solid"],
  ["PAUSED", "border-dashed"],
  ["HELD", "border-dotted"],
  ["EXECUTED", "border-solid"],
  ["CANCELLED", "border-double"],
] as const)("shows %s with its reason and cause event", (state, border) => {
  const action: components["schemas"]["Action"] = {
    id: "D-1",
    subject: "C-1001",
    kind: "delivery.recurring_friday",
    state,
    purpose: "fulfilment",
    reason: "Confirm the current address.",
    uses: ["delivery_address"],
    cause_event_id: "E11",
  };
  render(<ActionsPanel actions={[action]} />);

  const row = within(screen.getByRole("listitem"));
  const pill = row.getByText(state);
  expect(pill.classList.contains(border)).toBe(true);
  expect(pill.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  for (const text of ["D-1", "Confirm the current address.", "E11"]) {
    expect(row.getByText(text)).toBeDefined();
  }
});
