// @vitest-environment jsdom

import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { OpinionBar } from "@/entities/belief/opinion-bar";

afterEach(cleanup);

test("labels the three opinion segments and the projected probability independently", () => {
  render(<OpinionBar b={0.25} u={0.64} d={0.11} p={0.41} />);
  expect(screen.getByText("41%")).toBeDefined();
  expect(screen.getByText("best guess (P)")).toBeDefined();
  expect(
    within(screen.getByRole("list"))
      .getAllByRole("listitem")
      .map((row) => row.textContent),
  ).toEqual(["25% support", "64% unknown", "11% against"]);
});

test("shows zero values and rounds percentages to one decimal", () => {
  render(<OpinionBar b={0.12548} u={0.87452} d={0} p={0.56274} />);
  for (const text of [
    "12.5% support",
    "87.5% unknown",
    "0% against",
    "56.3%",
  ]) {
    expect(screen.getByText(text)).toBeDefined();
  }
});

test("shows a passing gate with an optional uncertainty limit", () => {
  render(
    <OpinionBar
      b={0.9}
      u={0.08}
      d={0.02}
      p={0.94}
      gate={{
        action: "refund.instant_no_photo",
        p_min: 0.9,
        max_u: null,
        required_root_kinds: ["sor"],
        forbidden_states: ["STALE"],
        met: true,
      }}
    />,
  );
  expect(screen.getByText(/Needs ≥ 90%/).textContent).toBe(
    "Needs ≥ 90% · has 94% → met",
  );
});
