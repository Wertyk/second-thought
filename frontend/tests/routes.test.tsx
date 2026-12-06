// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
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
  mode: components["schemas"]["MetaResponse"]["llm_mode"] = "replay",
) {
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  client.setQueryData(["meta"], {
    now: "2026-12-06T09:00:00+03:00",
    engine: "real",
    llm_mode: mode,
    daily_budget_remaining_usd: 0.125,
    customers: [
      { id: "C-1001", name: "Layla Al-Harbi" },
      { id: "C-1002", name: "Omar Haddad" },
      { id: "C-1003", name: "Layla Hassan" },
    ],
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
  ["/c/C-1001", "Layla Al-Harbi"],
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

test("shows the landing pitch, offset-aware demo clock and customers", async () => {
  renderRoute("/");
  expect(
    await screen.findByRole("heading", {
      name: "Memory that knows it might be wrong",
    }),
  ).toBeDefined();
  const session = within(screen.getByRole("region", { name: "Demo session" }));
  expect(session.getByText("Dec 6, 2026 09:00").getAttribute("datetime")).toBe(
    "2026-12-06T09:00:00+03:00",
  );
  expect(session.getByRole("button", { name: "Reset demo" })).toBeDefined();
  const customers = within(screen.getByRole("region", { name: "Customers" }));
  expect(
    customers.getAllByRole("link").map((link) => link.textContent),
  ).toEqual(["Layla Al-Harbi ", "Omar Haddad ", "Layla Hassan "]);
  expect(
    screen.getByRole("button", { name: "Start the 2-minute tour" }),
  ).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: /Signed forgetting/ })
      .getAttribute("href"),
  ).toBe("/?tour=3");
});

test.each(["live", "replay", "offline"] as const)(
  "shows the spending status for effective %s mode",
  async (mode) => {
    renderRoute("/", {}, mode);
    const session = within(
      await screen.findByRole("region", { name: "Demo session" }),
    );
    expect(session.getByText(mode, { exact: true })).toBeDefined();
    const recorded = session.queryByText(
      "Recorded responses (no live model spend)",
    );
    const budget = session.queryByText("Daily budget remaining:");
    if (mode === "live") {
      expect(budget).not.toBeNull();
      expect(session.getByText("$0.125", { exact: true })).toBeDefined();
      expect(recorded).toBeNull();
    } else {
      expect(recorded).not.toBeNull();
      expect(budget).toBeNull();
    }
  },
);

test("resumes the URL step, keeps the overlay across routes and exits in place", async () => {
  renderRoute("/about?tour=6&tourRun=synthetic-run");
  const tour = within(
    await screen.findByRole("complementary", { name: "Guided tour" }),
  );
  expect(tour.getByText(/Step 6 of 6/)).toBeDefined();
  const home = screen.getByRole("link", { name: "Second Thought" });
  expect(home.getAttribute("href")).toBe("/?tour=6&tourRun=synthetic-run");
  fireEvent.click(home);
  await screen.findByRole("button", { name: "Start the 2-minute tour" });
  expect(tour.getByText(/Step 6 of 6/)).toBeDefined();
  fireEvent.click(tour.getByRole("button", { name: "Exit" }));
  expect(
    await screen.findByRole("heading", {
      name: "Memory that knows it might be wrong",
    }),
  ).toBeDefined();
  expect(
    screen.queryByRole("complementary", { name: "Guided tour" }),
  ).toBeNull();
  expect(
    screen.getByRole("link", { name: "Second Thought" }).getAttribute("href"),
  ).toBe("/");
});
