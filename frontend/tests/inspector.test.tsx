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
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { routeTree } from "@/app/routeTree.gen";
import { memoryProvenance } from "@/features/memory-export/provenance";
import { receiptByIdQuery, receiptQuery } from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import type { components } from "@/shared/api/schema";

type Schema = components["schemas"];

const { fetchMemory } = vi.hoisted(() => ({
  fetchMemory: vi.fn<(request: Request) => Promise<Response>>(),
}));

vi.mock("@/shared/api/client", async (importOriginal) => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    ...(await importOriginal<typeof import("@/shared/api/client")>()),
    api: createClient({ baseUrl: "https://memory.test", fetch: fetchMemory }),
  };
});

const customer = { id: "C-test", name: "Synthetic Customer" };
const path = `/api/subjects/${customer.id}`;
const now = "2026-12-06T09:00:00+03:00";
const observed = "2026-12-04T09:00:00+03:00";

const belief: Schema["Belief"] = {
  id: "B-1",
  subject: customer.id,
  category: "Identity",
  attribute: "preferred_name",
  value: "Sample A",
  state: "KNOWN",
  b: 0.8,
  u: 0.2,
  d: 0,
  a: 0.5,
  p: 0.9,
  mentions: 2,
  independent_roots: 1,
  roots: [
    {
      id: "source-1",
      event_id: "E-1",
      who: "customer",
      channel: "whatsapp",
      kind: "direct",
      basis: "explicit",
      observed_at: observed,
      verified: true,
      weight: 1,
    },
  ],
  freshness: { age_days: 2, half_life_days: null },
  purposes: ["support", "marketing"],
  flags: [],
  purpose_ok: true,
  would_change_my_mind: [],
};

const erased = {
  events_shredded: 2,
  claims_deleted: 4,
  beliefs_revoked: 1,
  vectors_deleted: 5,
  summaries_shredded: 1,
  fts_rebuilt: true,
};

const restriction: Schema["Restriction"] = {
  id: "P-test",
  attribute: belief.attribute,
  subject: customer.id,
  purpose: "marketing",
  applied_at: now,
};

type RequestLog = { path: string; method: string; body: unknown };

function renderInspector({
  forgetPreviewWait,
  inspectorScenario,
  postForgetWait,
}: {
  forgetPreviewWait?: Promise<void>;
  inspectorScenario?: Partial<Schema["InspectorResponse"]>;
  postForgetWait?: Promise<void>;
} = {}) {
  const requests: RequestLog[] = [];
  let forgotten = false;
  let restricted = false;
  let current = belief;
  fetchMemory.mockImplementation(async (request) => {
    const pathname = new URL(request.url).pathname;
    const body = request.body ? await request.json() : null;
    requests.push({ path: pathname, method: request.method, body });
    switch (pathname) {
      case "/api/meta":
        return Response.json({ now, customers: [customer] });
      case "/api/calibration":
        return Response.json({ sources: [], series: [], synthetic: true });
      case "/api/receipts/T-test":
        return Response.json({ type: "reliance", id: "T-test" });
      case `${path}/inspector`:
        if (forgotten) await postForgetWait;
        return Response.json({
          customer,
          groups: forgotten
            ? {}
            : {
                Identity: [
                  {
                    ...current,
                    purposes: restricted ? ["support"] : current.purposes,
                  },
                ],
              },
          revoked: forgotten
            ? [
                {
                  attribute: belief.attribute,
                  category: belief.category,
                  receipt_id: "R-test",
                  forgotten_at: now,
                },
              ]
            : [],
          restrictions: restricted ? [restriction] : [],
          pending_consents: [],
          events: [],
          ...inspectorScenario,
        });
      case `${path}/forget/preview`: {
        await forgetPreviewWait;
        return Response.json({
          subject: customer.id,
          request: body,
          affected_attributes: [belief.attribute],
          affected_events: ["E-1", "E-2", "E-3"],
          paused_actions: ["D-1"],
          counts: erased,
          judgments_deleted: 6,
        });
      }
      case `${path}/forget`:
        forgotten = true;
        return Response.json({ receipt: { id: "R-test" } });
      case `${path}/restrict`:
        restricted = true;
        return Response.json({ restriction, active: true });
      case `${path}/restrict/P-test`:
        restricted = false;
        return Response.json({ restriction, active: false });
      case `${path}/beliefs/preferred_name/confirm`:
        return Response.json({ belief: current });
      case `${path}/beliefs/preferred_name/correct`:
        current = { ...belief, value: body.value };
        return Response.json({ belief: current });
      case `${path}/beliefs/preferred_name`:
        return Response.json({
          subject: customer.id,
          attribute: belief.attribute,
          candidates: [
            current,
            { ...belief, state: "SUPERSEDED", id: "B-old" },
          ],
          evidence: [],
        });
      default:
        return Response.json({ detail: "Not found" }, { status: 404 });
    }
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [`/me/${customer.id}`] }),
  });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { requests, client };
}

beforeEach(() => {
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  fetchMemory.mockReset();
});

const withinBelief = async () =>
  within(await screen.findByRole("article", { name: "Preferred name" }));

test("forgetting clears cached transcripts, receipt copies and metadata before the inspector refreshes", async () => {
  let releaseInspector = () => {};
  const postForgetWait = new Promise<void>((resolve) => {
    releaseInspector = resolve;
  });
  const { client } = renderInspector({ postForgetWait });
  const row = await withinBelief();
  const sentinel = "synthetic-cache-sentinel";
  const keys = [
    ["chat-turns", customer.id],
    receiptByIdQuery("T-cached").queryKey,
    receiptQuery(customer.id, "T-cached").queryKey,
  ];
  for (const key of keys) client.setQueryData(key, { sentinel });
  client.setQueryData(["meta"], {
    now,
    customers: [customer],
    suggestions: [
      { id: "T3", subject: customer.id, text: sentinel, channel: "whatsapp" },
    ],
  });
  fireEvent.click(row.getByRole("button", { name: "Forget" }));
  await screen.findByRole("heading", { name: "Blast radius" });
  fireEvent.click(screen.getByRole("button", { name: "Confirm forgetting" }));
  try {
    await waitFor(() => {
      for (const key of keys) expect(client.getQueryData(key)).toBeUndefined();
      expect(client.getQueryData(metaQuery.queryKey)).toEqual({
        now,
        customers: [customer],
      });
    });
    expect(screen.queryByText("Sample A")).toBeNull();
  } finally {
    releaseInspector();
  }
  await screen.findByText("Memory forgotten.");
});

test.each([
  {
    category: "orders.authorized_pickup",
    attribute: "authorized_pickup",
    value: "synthetic-fresh-pickup",
    name: "Authorized pickup",
    section: "Orders",
  },
  {
    category: "health.condition",
    attribute: "health_condition",
    value: "synthetic-consented-condition",
    name: "Health condition",
    section: "Health & sensitive",
  },
])(
  "shows the current $attribute and its controls alongside the historical receipt",
  async ({ category, attribute, value, name, section }) => {
    renderInspector({
      inspectorScenario: {
        groups: { [category]: [{ ...belief, category, attribute, value }] },
        revoked: [
          {
            category,
            attribute,
            forgotten_at: now,
            receipt_id: "R-historical",
          },
        ],
      },
    });
    const current = within(await screen.findByRole("article", { name }));
    const region = within(screen.getByRole("region", { name: section }));
    expect(current.getByText(value)).toBeDefined();
    expect(current.getByRole("button", { name: "Restrict" })).toBeDefined();
    expect(current.getByRole("button", { name: "Forget" })).toBeDefined();
    expect(
      region.getByRole("link", { name: "View receipt R-historical" }),
    ).toBeDefined();
  },
);

test("an inherited category restriction remains visible after it removes the last allowed purpose", async () => {
  const category = "location.address";
  renderInspector({
    inspectorScenario: {
      groups: {
        [category]: [
          {
            ...belief,
            category,
            attribute: "delivery_address",
            purposes: [],
          },
        ],
      },
      restrictions: [
        { ...restriction, attribute: "location", purpose: "fulfilment" },
      ],
    },
  });
  const row = within(
    await screen.findByRole("article", { name: "Delivery address" }),
  );
  fireEvent.click(row.getByRole("button", { name: "Restrict (1)" }));
  const toggle = row.getByRole<HTMLInputElement>("checkbox", {
    name: "Restrict Fulfilment",
  });
  expect(toggle.checked).toBe(true);
  expect(toggle.disabled).toBe(true);
  expect(row.getByText("Broader restriction (location)")).toBeDefined();
});

test("groups identity leaves together and sends the registry root for category forgetting", async () => {
  const { requests } = renderInspector({
    inspectorScenario: {
      groups: {
        "identity.name": [{ ...belief, category: "identity.name" }],
        "identity.phone": [
          {
            ...belief,
            id: "B-phone",
            category: "identity.phone",
            attribute: "verified_phone",
          },
        ],
      },
    },
  });
  const identity = within(
    await screen.findByRole("region", { name: /^Identity$/ }),
  );
  expect(identity.getAllByRole("article")).toHaveLength(2);
  fireEvent.click(identity.getByRole("button", { name: "Forget category" }));
  await screen.findByRole("heading", { name: "Blast radius" });
  expect(
    requests.find((call) => call.path.endsWith("/forget/preview"))?.body,
  ).toEqual({ kind: "category", target: "identity" });
});

test("shows all preview counts before allowing a belief to be forgotten", async () => {
  let releasePreview: () => void = () => {};
  const forgetPreviewWait = new Promise<void>((resolve) => {
    releasePreview = resolve;
  });
  const { requests } = renderInspector({ forgetPreviewWait });
  const row = await withinBelief();
  expect(row.getByText("Sample A")).toBeDefined();
  expect(row.getByText("KNOWN")).toBeDefined();
  expect(row.getByText("90%")).toBeDefined();
  expect(row.getByTestId("opinion-bar")).toBeDefined();
  expect(await row.findByText("2 days ago")).toBeDefined();
  expect(row.getByText(/from 2 sources \(1 independent\)/)).toBeDefined();
  expect(
    within(row.getByRole("list", { name: "Allowed purposes" })).getByText(
      "Marketing",
    ),
  ).toBeDefined();

  fireEvent.click(row.getByRole("button", { name: "Forget" }));
  const dialog = within(
    await screen.findByRole("dialog", { name: "Forget Preferred name" }),
  );
  const confirm = dialog.getByRole<HTMLButtonElement>("button", {
    name: "Confirm forgetting",
  });
  expect(confirm.disabled).toBe(true);
  releasePreview();
  await dialog.findByText("Blast radius");
  for (const [label, count] of [
    ["Events affected", 3],
    ["Claims deleted", 4],
    ["Beliefs revoked", 1],
    ["Vectors deleted", 5],
    ["Summaries shredded", 1],
    ["Actions paused", 1],
    ["Judgments deleted", 6],
  ] as const) {
    expect(dialog.getByText(label).nextElementSibling?.textContent).toBe(
      String(count),
    );
  }
  expect(requests.some((call) => call.path === `${path}/forget`)).toBe(false);
  expect(confirm.disabled).toBe(false);
  fireEvent.click(confirm);
  const identity = within(
    await screen.findByRole("region", { name: "Identity" }),
  );
  expect(
    (
      await identity.findByRole("link", { name: "View receipt R-test" })
    ).getAttribute("href"),
  ).toBe("/receipts/R-test");
  expect(identity.getByText(/Forgotten/)).toBeDefined();
  expect(screen.queryByText("Sample A")).toBeNull();
  expect(
    requests.filter((call) => call.path.startsWith(`${path}/forget`)),
  ).toEqual([
    {
      path: `${path}/forget/preview`,
      method: "POST",
      body: { kind: "fact", target: belief.attribute },
    },
    {
      path: `${path}/forget`,
      method: "POST",
      body: { kind: "fact", target: belief.attribute },
    },
  ]);
});

test("previews a category and requires acknowledgement before forgetting everything", async () => {
  const { requests } = renderInspector();
  await withinBelief();
  fireEvent.click(screen.getByRole("button", { name: "Forget category" }));
  const category = within(
    await screen.findByRole("dialog", { name: "Forget Identity" }),
  );
  await category.findByText("Blast radius");
  fireEvent.click(category.getByRole("button", { name: "Cancel" }));

  fireEvent.click(
    screen.getByRole("button", { name: "Forget everything about me" }),
  );
  const all = within(
    await screen.findByRole("dialog", { name: "Forget everything about me" }),
  );
  await all.findByText("Blast radius");
  const confirm = all.getByRole<HTMLButtonElement>("button", {
    name: "Confirm forgetting",
  });
  expect(confirm.disabled).toBe(true);
  fireEvent.click(all.getByRole("checkbox", { name: /I understand/ }));
  expect(confirm.disabled).toBe(false);
  expect(requests.some((call) => call.path === `${path}/forget`)).toBe(false);
  fireEvent.click(confirm);
  await screen.findByText("Memory forgotten.");
  expect(
    requests
      .filter((call) => call.path.startsWith(`${path}/forget`))
      .map(({ body }) => body),
  ).toEqual([
    { kind: "category", target: "Identity" },
    { kind: "subject" },
    { kind: "subject" },
  ]);
});

test("restricts and lifts an allowed purpose with the returned restriction ID", async () => {
  const { requests } = renderInspector();
  const row = await withinBelief();
  fireEvent.click(row.getByRole("button", { name: "Restrict" }));
  expect(row.getByText(/keeps this memory/)).toBeDefined();
  const marketing = row.getByRole<HTMLInputElement>("checkbox", {
    name: "Restrict Marketing",
  });
  const chips = within(row.getByRole("list", { name: "Allowed purposes" }));
  expect(marketing.checked).toBe(false);
  fireEvent.click(marketing);
  await waitFor(() => {
    expect(marketing.checked).toBe(true);
    expect(marketing.disabled).toBe(false);
    expect(chips.queryByText("Marketing")).toBeNull();
  });
  expect(row.getByText("Sample A")).toBeDefined();
  fireEvent.click(marketing);
  await waitFor(() => {
    expect(marketing.checked).toBe(false);
    expect(marketing.disabled).toBe(false);
    expect(chips.getByText("Marketing")).toBeDefined();
  });
  expect(
    requests.filter((call) => call.path.startsWith(`${path}/restrict`)),
  ).toEqual([
    {
      path: `${path}/restrict`,
      method: "POST",
      body: { attribute: belief.attribute, purpose: "marketing" },
    },
    { path: `${path}/restrict/P-test`, method: "DELETE", body: null },
  ]);
});

test("confirms and corrects memory, refreshes the inspector, receipts and calibration, and shows the superseded value", async () => {
  const { client, requests } = renderInspector();
  await client.fetchQuery(receiptQuery(customer.id, "T-test"));
  const row = await withinBelief();
  fireEvent.click(row.getByRole("button", { name: "Confirm" }));
  await row.findByText("Confirmed.");
  fireEvent.click(row.getByRole("button", { name: "Correct" }));
  const dialog = within(
    await screen.findByRole("dialog", { name: "Correct Preferred name" }),
  );
  fireEvent.change(dialog.getByRole("textbox", { name: "New value" }), {
    target: { value: "Sample B" },
  });
  fireEvent.click(dialog.getByRole("button", { name: "Save correction" }));

  expect(await row.findByText("Sample B")).toBeDefined();
  const previous = within(
    await row.findByRole("list", { name: "Previous values" }),
  );
  expect(previous.getByText("SUPERSEDED")).toBeDefined();
  expect(previous.getByText("Sample A").tagName).toBe("S");
  expect(requests.filter(({ method }) => method === "POST")).toEqual([
    {
      path: `${path}/beliefs/preferred_name/confirm`,
      method: "POST",
      body: { belief_id: belief.id, value: "Sample A" },
    },
    {
      path: `${path}/beliefs/preferred_name/correct`,
      method: "POST",
      body: { belief_id: belief.id, value: "Sample B" },
    },
  ]);
  expect(
    requests.filter(({ path: url }) => url === `${path}/inspector`),
  ).toHaveLength(3);
  expect(
    requests.filter(({ path: url }) => url === "/api/receipts/T-test"),
  ).toHaveLength(3);
  expect(
    requests.filter(({ path: url }) => url === "/api/calibration"),
  ).toHaveLength(2);
});

test("exports belief and claim provenance with links and omits erased data", () => {
  const event: Schema["Event"] = {
    id: "E-1",
    subject: customer.id,
    channel: "whatsapp",
    who: "customer",
    verified: true,
    observed_at: observed,
    recorded_at: observed,
    status: "recorded",
    purposes: ["support"],
  };
  const claim: Schema["Claim"] = {
    id: "C-1",
    event_id: event.id,
    subject: customer.id,
    attribute: belief.attribute,
    value: belief.value,
    basis: "explicit",
    root_id: "source-1",
    observed_at: observed,
    recorded_at: observed,
  };
  const revoked = {
    ...belief,
    id: "B-forgotten",
    attribute: "forgotten_fact",
    value: "ERASED_SENTINEL",
    state: "REVOKED",
  } as const;
  const prov = memoryProvenance({
    subject: customer.id,
    valid_at: now,
    tx_at: now,
    timeline: [
      event,
      {
        ...event,
        id: "E-forgotten",
        status: "shredded",
        text: "ERASED_SENTINEL",
      },
    ],
    nodes: [
      {
        data: {
          id: claim.id,
          type: "claim",
          label: claim.attribute,
          state: "recorded",
          claim,
        },
      },
      {
        data: {
          id: belief.id,
          type: "belief",
          label: belief.attribute,
          state: belief.state,
          belief,
        },
      },
      {
        data: {
          id: revoked.id,
          type: "belief",
          label: revoked.attribute,
          state: revoked.state,
          belief: revoked,
        },
      },
    ],
    edges: [
      {
        data: {
          id: "supports-1",
          source: claim.id,
          target: belief.id,
          type: "supports",
        },
      },
      {
        data: {
          id: "supports-erased",
          source: claim.id,
          target: revoked.id,
          type: "supports",
        },
      },
    ],
  });
  expect(Object.keys(prov.entity)).toEqual(["st:claim-C-1", "st:belief-B-1"]);
  expect(Object.keys(prov.activity)).toEqual(["st:event-E-1"]);
  expect(Object.values(prov.agent)).toEqual([
    { "prov:label": "customer", "st:channel": "whatsapp" },
  ]);
  expect(Object.values(prov.wasDerivedFrom)).toEqual([
    {
      "prov:generatedEntity": "st:belief-B-1",
      "prov:usedEntity": "st:claim-C-1",
    },
  ]);
  expect(Object.values(prov.wasGeneratedBy)).toEqual([
    {
      "prov:entity": "st:claim-C-1",
      "prov:activity": "st:event-E-1",
    },
  ]);
  expect(JSON.stringify(prov)).not.toContain("ERASED_SENTINEL");
});
