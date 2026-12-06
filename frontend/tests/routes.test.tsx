// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { routeTree } from "@/app/routeTree.gen";
import { receiptByIdQuery } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";

type Agent = components["schemas"]["Agent"];
type Action = components["schemas"]["Action"];

beforeEach(() => {
  // jsdom has no layout or scrolling implementation.
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderRoute(
  path: string,
  actions: Partial<Record<Agent, Action[]>> = {},
) {
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  client.setQueryData(["meta"], {
    customers: [{ id: "C-1001", name: "C-1001" }],
    suggestions: [],
  });
  client.setQueryData(["inspector", "C-1001"], {
    customer: { id: "C-1001", name: "C-1001" },
    groups: {},
    revoked: [],
    restrictions: [],
    events: [],
  });
  client.setQueryData(["calibration"], {
    series: [],
    sources: [],
    synthetic: true,
  });
  client.setQueryData(
    ["actions", "C-1001", "baseline"],
    actions.baseline ?? [],
  );
  client.setQueryData(
    ["actions", "C-1001", "second_thought"],
    actions.second_thought ?? [],
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return client;
}

test.each([
  ["/c/C-1001", "C-1001"],
  ["/me/C-1001", "What do you remember about me?"],
  ["/graph/C-1001", "Justification graph"],
  ["/receipts/R-1001", "Receipt"],
  ["/calibration", "Calibration"],
  ["/eval", "Evaluation"],
  ["/log/C-1001", "Ledger"],
  ["/about", "About"],
])("renders the route for %s", async (path, name) => {
  renderRoute(path);
  expect(await screen.findByRole("heading", { name })).toBeDefined();
});

test("renders a standalone turn receipt with the existing reliance card", async () => {
  const receipt: components["schemas"]["RelianceReceipt"] = {
    id: "T-synthetic",
    type: "reliance",
    decision: { kind: "ASK", reason_code: "needs_confirmation", action: null },
    relied_on: [],
    premise_checks: [],
    branches: [],
    verification: { chosen: null, cost: null, rejected: [] },
    outcome_invariant: false,
    excluded: { revoked: 0, restricted: 0 },
    llm: [],
  };
  const client = renderRoute(`/receipts/${receipt.id}`);
  client.setQueryData(receiptByIdQuery(receipt.id).queryKey, receipt);
  const card = within(
    await screen.findByRole("region", { name: "Reliance receipt" }),
  );
  expect(card.getByTestId("gate-decision-line").textContent).toBe("ASK");
});

test("renders each agent's logged actions and reasons in its own column", async () => {
  const refund: Pick<Action, "subject" | "kind" | "purpose" | "uses"> = {
    subject: "C-1001",
    kind: "refund.instant_no_photo",
    purpose: "support",
    uses: ["loyalty_tier"],
  };
  renderRoute("/c/C-1001", {
    baseline: [
      {
        ...refund,
        id: "B-2",
        state: "EXECUTED",
        reason: "Gold refund issued.",
      },
    ],
    second_thought: [
      {
        ...refund,
        id: "D-2",
        state: "HELD",
        reason: "Awaiting loyalty verification.",
      },
    ],
  });

  for (const [agent, state, reason] of [
    ["Typical agent memory", "EXECUTED", "Gold refund issued."],
    ["Second Thought", "HELD", "Awaiting loyalty verification."],
  ] as const) {
    const column = within(await screen.findByRole("region", { name: agent }));
    const log = within(column.getByRole("region", { name: "Action log" }));
    const row = within(log.getByRole("listitem"));
    expect(row.getByText(state)).toBeDefined();
    expect(row.getByText(reason)).toBeDefined();
  }
});
