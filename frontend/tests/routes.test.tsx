// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { routeTree } from "@/app/routeTree.gen";
import { receiptByIdQuery, receiptQuery } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";

type Agent = components["schemas"]["Agent"];
type Action = components["schemas"]["Action"];
const erasure: components["schemas"]["ErasureCounts"] = {
  actions_flagged: 0,
  actions_paused: 0,
  beliefs_recomputed: 0,
  beliefs_revoked: 1,
  calibration_rows_deleted: 0,
  calibration_rows_recomputed: 0,
  claims_deleted: 1,
  decisions_shredded: 0,
  deks_destroyed: 1,
  derived_claims_deleted: 0,
  edges_deleted: 0,
  events_shredded: 1,
  fts_docs_deleted: 0,
  fts_rebuilt: false,
  judgments_deleted: 0,
  siblings_redacted: 0,
  summaries_shredded: 0,
  vectors_deleted: 1,
};

const { fetchRoute } = vi.hoisted(() => ({
  fetchRoute: vi.fn<(request: Request) => Promise<Response>>(),
}));

vi.mock("@/shared/api/client", async (importOriginal) => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    ...(await importOriginal<typeof import("@/shared/api/client")>()),
    api: createClient({ baseUrl: "https://routes.test", fetch: fetchRoute }),
  };
});

const reliance: components["schemas"]["RelianceReceipt"] = {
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

beforeEach(() => {
  // jsdom has no layout or scrolling implementation.
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  fetchRoute.mockImplementation(async () =>
    Response.json({ detail: "Not found" }, { status: 404 }),
  );
});

afterEach(() => {
  cleanup();
  fetchRoute.mockReset();
  vi.restoreAllMocks();
});

function renderRoute(
  path: string,
  actions: Partial<Record<Agent, Action[]>> = {},
  mode: components["schemas"]["MetaResponse"]["llm_mode"] = "replay",
  miss: components["schemas"]["MetaResponse"]["replay_miss"] = "offline",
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
    replay_miss: miss,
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

test("shows readable source labels and preserves the raw calibration keys", async () => {
  const sources = [
    ["sor:billing", "Billing system record"],
    ["sor:fulfilment_partner", "Fulfilment partner system record"],
    ["verify:bank", "Bank verification"],
    ["customer/email/none", "Email · unverified"],
    ["customer/whatsapp/channel_match", "WhatsApp · channel match"],
    ["customer/voice/caller_id", "Voice · caller ID"],
    ["customer/voice/otp", "Voice · OTP"],
    ["crm_sync_relay", "CRM sync relay"],
    ["plan/official", "Official plan"],
    ["new_source/relay", "New source relay"],
  ] as const;
  const client = renderRoute("/calibration");
  await act(async () => {
    client.setQueryData(["calibration"], {
      series: [],
      sources: sources.map(([source], index) => ({
        source,
        alpha: 4,
        beta: 1,
        mean: 0.8,
        interval_90: [0.6, 0.95],
        n: index,
      })),
      synthetic: true,
    } satisfies components["schemas"]["CalibrationResponse"]);
  });
  const table = within(
    await screen.findByRole("region", { name: "Source reliability" }),
  );
  for (const [index, [key, name]] of sources.entries()) {
    const rowheader = table.getByRole("rowheader", { name });
    expect(rowheader.getAttribute("title")).toBe(key);
    const row = rowheader.closest("tr");
    if (!row) throw new Error(`Missing source row for ${key}`);
    expect(within(row).getAllByRole("cell").at(-1)?.textContent).toBe(
      String(index),
    );
  }
});

test("renders a standalone turn receipt with the existing reliance card", async () => {
  fetchRoute.mockResolvedValueOnce(Response.json(reliance));
  renderRoute(`/receipts/${reliance.id}`);
  const card = within(
    await screen.findByRole("region", { name: "Reliance receipt" }),
  );
  expect(card.getByTestId("gate-decision-line").textContent).toBe("ASK");
});

test("hides the old receipt when the ledger returns 404 on refetch", async () => {
  fetchRoute.mockResolvedValueOnce(Response.json(reliance));
  const client = renderRoute(`/receipts/${reliance.id}`);
  const { queryKey } = receiptByIdQuery(reliance.id);
  await screen.findByRole("region", { name: "Reliance receipt" });
  await act(() => client.invalidateQueries({ queryKey }));
  const alert = await screen.findByRole("alert");
  expect(screen.queryByRole("region", { name: "Reliance receipt" })).toBeNull();
  expect(alert.textContent).toContain("Receipt unavailable");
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

test("cancels the ordinary chat preview and purges cached evidence after confirmation", async () => {
  const customer = "C-1001";
  const client = renderRoute(`/c/${customer}`);
  const answer = {
    decision: { kind: "ASK", reason_code: "confirm_forget", action: null },
    reply: "Review the records affected and confirm.",
    graph_delta: {},
    forget_preview: {
      subject: customer,
      request: {
        kind: "fact",
        target: "health_condition",
        restrict_purpose: "recommendations",
        restrict_target: "health",
      },
      affected_attributes: ["health_condition"],
      affected_events: ["E04"],
      paused_actions: [],
      counts: erasure,
      judgments_deleted: 0,
    },
  } satisfies Omit<components["schemas"]["TurnResult"], "receipt">;
  const transcript = ["chat-turns", customer];
  const turn = {
    message: "Forget that health detail and restrict health recommendations.",
    now: "2026-12-06T09:00:00+03:00",
    answers: {
      second_thought: {
        ...answer,
        receipt: {
          ...reliance,
          id: "synthetic-preview",
          decision: answer.decision,
        },
      } satisfies components["schemas"]["TurnResult"],
    },
  };
  client.setQueryData(transcript, [turn]);
  const review = within(
    await screen.findByRole("region", { name: "Review forget request" }),
  );
  expect(review.getByText("Forget health condition")).toBeDefined();
  expect(
    review.getByText("Restrict recommendations for health."),
  ).toBeDefined();
  expect(
    review.getByRole("button", { name: "Confirm forgetting" }),
  ).toBeDefined();
  fireEvent.click(review.getByRole("button", { name: "Cancel" }));
  await waitFor(() => {
    expect(
      screen.queryByRole("region", { name: "Review forget request" }),
    ).toBeNull();
  });

  const sentinel = "synthetic-erased-chat-sentinel";
  const cachedReceipt = {
    ...reliance,
    decision: { ...reliance.decision, reason_code: sentinel },
  };
  const standaloneKey = receiptByIdQuery(cachedReceipt.id).queryKey;
  const chatReceiptKey = receiptQuery(customer, cachedReceipt.id).queryKey;
  client.setQueryData(standaloneKey, cachedReceipt);
  client.setQueryData(transcript, [
    {
      ...turn,
      message: sentinel,
      answers: {
        second_thought: {
          ...answer,
          forget_preview: null,
          receipt: cachedReceipt,
        },
      },
    },
    turn,
  ]);
  const signedReceipt = {
    id: "F-synthetic",
    type: "forget",
    subject: customer,
  };
  fetchRoute.mockImplementation(async (request) => {
    const path = new URL(request.url).pathname;
    if (path === `/api/subjects/${customer}/forget`) {
      expect(await request.json()).toEqual(answer.forget_preview.request);
      return Response.json({ receipt: signedReceipt });
    }
    if (path === "/api/meta") {
      return Response.json({
        now: turn.now,
        customers: [{ id: customer, name: "Synthetic customer" }],
        suggestions: [],
      });
    }
    return Response.json({ actions: [] });
  });
  const confirm = await screen.findByRole("button", {
    name: "Confirm forgetting",
  });
  expect(client.getQueryData(chatReceiptKey)).toEqual(cachedReceipt);
  fireEvent.click(confirm);
  const link = await screen.findByRole("link", {
    name: "View signed forget receipt",
  });
  expect(link.getAttribute("href")).toBe("/receipts/F-synthetic");
  expect(
    client.getQueryData(receiptByIdQuery(signedReceipt.id).queryKey),
  ).toEqual(signedReceipt);
  expect(client.getQueryData(standaloneKey)).toBeUndefined();
  expect(client.getQueryData(chatReceiptKey)).toBeUndefined();
  expect(client.getQueryData(transcript)).toEqual([]);
  expect(screen.queryByText(sentinel)).toBeNull();
});

test("shows destroyed ledger payloads and links only the events listed on the forget receipt", async () => {
  const customer = "C-1001";
  const client = renderRoute(`/log/${customer}`);
  const timestamp = "2026-11-20T09:00:00+03:00";
  const archived = {
    subject: customer,
    status: "shredded",
    channel: "shredded",
    who: "redacted",
    observed_at: timestamp,
    recorded_at: timestamp,
    verified: false,
    purposes: [],
  } satisfies Omit<components["schemas"]["Event"], "id">;
  client.setQueryData(["inspector", customer], {
    customer: { id: customer, name: "Synthetic customer" },
    events: [
      { ...archived, id: "E-1" },
      { ...archived, id: "E-2" },
    ],
    revoked: [
      {
        attribute: "health_condition",
        receipt_id: "R-1",
        forgotten_at: timestamp,
      },
    ],
    groups: {},
    pending_consents: [],
    restrictions: [],
  } satisfies components["schemas"]["InspectorResponse"]);
  const receipt: components["schemas"]["ForgetReceipt"] = {
    id: "R-1",
    subject: customer,
    type: "forget",
    events_shredded: ["E-1"],
    synthetic: true,
    operation: "forget",
    receipt_version: 2,
    issued_at: timestamp,
    request: { kind: "fact", target: "health_condition" },
    tombstone: { category: "health_condition", value_hmac: "synthetic-hmac" },
    erased: erasure,
    hygiene: {
      fts_rebuilt: true,
      wal_checkpointed: true,
      vacuumed: true,
      secure_delete: true,
      vec_rebuilt: true,
      wal_bytes_after: 0,
    },
    leak_probe: {
      subject: customer,
      synthetic: true,
      status: "not_run",
      total: 0,
      leaked: 0,
      baseline_leaked: 0,
      positive_control: 0,
      probes: [],
    },
    not_covered: [],
    signer: {
      algorithm: "Ed25519",
      key_id: "synthetic",
      public_key: "synthetic",
    },
    signature: "synthetic",
  };
  client.setQueryData(receiptQuery(customer, "R-1").queryKey, receipt);
  const table = within(
    await screen.findByRole("table", { name: "Ledger events" }),
  );
  const first = within(table.getByRole("row", { name: /^E-1 / }));
  const second = within(table.getByRole("row", { name: /^E-2 / }));
  expect(first.getByText("Payload destroyed")).toBeDefined();
  expect(second.getByText("Payload destroyed")).toBeDefined();
  expect(
    first
      .getByRole("link", { name: "View forget receipt" })
      .getAttribute("href"),
  ).toBe("/receipts/R-1");
  expect(
    second.queryByRole("link", { name: "View forget receipt" }),
  ).toBeNull();
});

test("renders Exhibit A and the landing figures from read-only case and evaluation data", async () => {
  const subject = "C-1001";
  fetchRoute.mockImplementation(async (request) => {
    const { pathname } = new URL(request.url);
    if (pathname === "/api/eval/results") {
      return Response.json({
        suites: [
          {
            name: "own",
            split: "dev",
            metrics: [
              {
                name: "unsafe_action_rate",
                category: "overall",
                policy: "second-thought",
                numerator: 7,
                denominator: 31,
              },
              {
                name: "unsafe_action_rate",
                category: "overall",
                policy: "naive",
                numerator: 11,
                denominator: 31,
              },
            ],
          },
        ],
      });
    }
    return Response.json({ detail: "Not found" }, { status: 404 });
  });
  const client = renderRoute("/");
  await act(async () => {
    client.setQueryData(["inspector", subject], {
      customer: { id: subject, name: "Synthetic customer" },
      groups: {
        address: [
          {
            attribute: "delivery_address",
            value: "Sample old address",
            state: "STALE",
            p: 0.612,
            flags: [],
          },
          {
            attribute: "timezone",
            value: "Sample timezone",
            state: "STALE",
            flags: [],
          },
        ],
      },
      events: [],
    });
    client.setQueryData(
      ["actions", subject, "second_thought"],
      [
        {
          id: "D-test",
          kind: "schedule_delivery",
          state: "PAUSED",
        },
      ],
    );
  });

  const exhibit = within(
    await screen.findByRole("article", { name: "Exhibit A" }),
  );
  for (const text of [
    "STALE",
    "Sample old address",
    "P 61.2%",
    "2",
    "PAUSED",
    "D-test",
  ]) {
    expect(exhibit.getByText(text, { exact: true })).toBeDefined();
  }
  fireEvent.click(
    exhibit.getByRole("button", { name: "Typical agent memory" }),
  );
  expect(
    exhibit.getByText(/Typical memory can reuse the last saved address/),
  ).toBeDefined();
  expect(exhibit.queryByText("P 61.2%")).toBeNull();
  fireEvent.click(exhibit.getByRole("button", { name: "Second Thought" }));
  expect(exhibit.getByText("P 61.2%")).toBeDefined();
  const measured = within(
    screen.getByRole("region", { name: "Measured, not claimed" }),
  );
  expect(await measured.findByText("7/31")).toBeDefined();
  expect(measured.getByText("11/31")).toBeDefined();
  expect(fetchRoute.mock.calls.map(([request]) => request.method)).toEqual([
    "GET",
  ]);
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
    customers.getAllByRole("link").map((link) => link.getAttribute("href")),
  ).toEqual(["/c/C-1001", "/c/C-1002", "/c/C-1003"]);
  for (const [name, id] of [
    ["Layla Al-Harbi", "C-1001"],
    ["Omar Haddad", "C-1002"],
    ["Layla Hassan", "C-1003"],
  ]) {
    expect(customers.getByRole("link", { name }).textContent).toContain(id);
  }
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
    } else if (mode === "replay") {
      expect(recorded).not.toBeNull();
      expect(budget).toBeNull();
    } else {
      expect(recorded).toBeNull();
      expect(
        session.getByText("Deterministic rules (no live model spend)"),
      ).toBeDefined();
      expect(budget).toBeNull();
    }
  },
);

test.each([
  ["live", "Replay misses can call the live model.", true],
  ["offline", "Replay misses use deterministic rules.", false],
  ["error", "Replay misses return an error.", false],
] as const)(
  "shows the effective %s replay-miss policy and its spending implication",
  async (miss, description, canSpend) => {
    renderRoute("/", {}, "replay", miss);
    const session = within(
      await screen.findByRole("region", { name: "Demo session" }),
    );
    expect(session.getByText(description)).toBeDefined();
    expect(
      Boolean(session.queryByText("Recorded responses (no live model spend)")),
    ).toBe(!canSpend);
    expect(Boolean(session.queryByText("Daily budget remaining:"))).toBe(
      canSpend,
    );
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

async function siteHeader() {
  const nav = await screen.findByRole("navigation", { name: "Main" });
  const header = nav.closest("header");
  if (!header) throw new Error("Missing site header");
  return within(header);
}

async function openJudgeDialog() {
  const client = renderRoute("/");
  const meta = {
    ...client.getQueryData<components["schemas"]["MetaResponse"]>(["meta"]),
    judge_sign_in_available: true,
    is_judge: false,
    live_model_paused: true,
  };
  await act(async () => {
    client.setQueryData(["meta"], meta);
  });
  const header = await siteHeader();
  const button = await header.findByRole("button", { name: "Judge sign-in" });
  expect(header.getByText("Recorded responses")).toBeDefined();
  expect(screen.queryByText(/Live model paused/)).toBeNull();
  button.focus();
  fireEvent.click(button);
  const dialog = within(
    await screen.findByRole("dialog", { name: "Judge sign-in" }),
  );
  const login = dialog.getByLabelText("Login");
  const password = dialog.getByLabelText("Password");
  expect(login.getAttribute("autocomplete")).toBe("username");
  expect(password.getAttribute("type")).toBe("password");
  expect(password.getAttribute("autocomplete")).toBe("current-password");
  const credentials = {
    login: crypto.randomUUID(),
    password: crypto.randomUUID(),
  };
  fireEvent.change(login, { target: { value: credentials.login } });
  fireEvent.change(password, { target: { value: credentials.password } });
  const submit = dialog.getByRole("button", { name: "Sign in" });
  fetchRoute.mockClear();
  return { client, meta, header, button, dialog, credentials, submit };
}

test("judge sign-in and sign-out update the mode chip and refresh session metadata", async () => {
  const { client, meta, header, credentials, submit } = await openJudgeDialog();
  const status = { judge_sign_in_available: true, is_judge: true };
  fetchRoute
    .mockResolvedValueOnce(Response.json(status))
    .mockResolvedValueOnce(
      Response.json({
        ...meta,
        ...status,
        replay_miss: "live",
        live_model_paused: false,
      }),
    )
    .mockResolvedValueOnce(Response.json({ ...status, is_judge: false }))
    .mockResolvedValueOnce(Response.json(meta));
  fireEvent.click(submit);
  const signOut = await header.findByRole("button", { name: "Sign out" });
  expect(header.getByText("Live model · judge")).toBeDefined();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText(/without a spending cap/)).toBeDefined();
  expect(screen.queryByText("Daily budget remaining:")).toBeNull();
  const post = fetchRoute.mock.calls[0]?.[0];
  expect(await post?.json()).toEqual(credentials);
  expect(client.getMutationCache().getAll()).toHaveLength(0);
  expect(JSON.stringify(client.getQueryData(["meta"]))).not.toContain(
    credentials.password,
  );
  fireEvent.click(signOut);
  await header.findByRole("button", { name: "Judge sign-in" });
  expect(header.getByText("Recorded responses")).toBeDefined();
  await waitFor(() => expect(fetchRoute).toHaveBeenCalledTimes(4));
  expect(
    fetchRoute.mock.calls.map(([request]) => [
      request.method,
      new URL(request.url).pathname,
    ]),
  ).toEqual([
    ["POST", "/api/judge/session"],
    ["GET", "/api/meta"],
    ["DELETE", "/api/judge/session"],
    ["GET", "/api/meta"],
  ]);
});

test.each([
  [401, "Login or password is incorrect."],
  [429, "Too many attempts. Try again in a few minutes."],
] as const)(
  "judge sign-in announces a %i inline and Escape restores focus",
  async (status, message) => {
    const { button, dialog, submit } = await openJudgeDialog();
    fetchRoute.mockResolvedValueOnce(
      Response.json({ detail: "Server error" }, { status }),
    );
    fireEvent.click(submit);
    expect((await dialog.findByRole("alert")).textContent).toBe(message);
    expect(fetchRoute).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(document.activeElement).toBe(button));
    expect(screen.queryByRole("dialog")).toBeNull();
  },
);

test("without judge sign-in the original paused banner remains visible", async () => {
  const client = renderRoute("/");
  await act(async () => {
    client.setQueryData<components["schemas"]["MetaResponse"]>(
      ["meta"],
      (meta) => meta && { ...meta, live_model_paused: true },
    );
  });
  await screen.findByText("Live model paused — showing recorded responses");
  const header = await siteHeader();
  expect(header.queryByRole("button", { name: "Judge sign-in" })).toBeNull();
  expect(header.queryByText("Recorded responses")).toBeNull();
});
