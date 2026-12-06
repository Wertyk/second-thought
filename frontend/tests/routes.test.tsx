// @vitest-environment jsdom

import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { routeTree } from "@/app/routeTree.gen";

beforeEach(() => {
  // jsdom has no layout or scrolling implementation.
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test.each([
  ["/c/C-1001", "Split chat"],
  ["/me/C-1001", "Memory inspector"],
  ["/graph/C-1001", "Graph"],
  ["/receipts/R-1001", "Receipt"],
  ["/calibration", "Calibration"],
  ["/eval", "Evaluation"],
  ["/log/C-1001", "Ledger"],
  ["/about", "About"],
])("renders the placeholder for %s", async (path, name) => {
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  });

  render(<RouterProvider router={router} />);

  expect(await screen.findByRole("heading", { name })).toBeDefined();
});
