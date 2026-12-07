// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { ForgetReceiptView } from "@/features/forget-receipt/forget-receipt";
import type { ForgetReceipt } from "@/features/forget-receipt/receipt-data";

const { fetchReceipt } = vi.hoisted(() => ({
  fetchReceipt: vi.fn<(request: Request) => Promise<Response>>(),
}));

vi.mock("@/shared/api/client", async (importOriginal) => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    ...(await importOriginal<typeof import("@/shared/api/client")>()),
    api: createClient({
      baseUrl: "https://receipts.test",
      fetch: fetchReceipt,
    }),
  };
});

const emptyErasure: ForgetReceipt["erased"] = {
  actions_flagged: 0,
  actions_paused: 0,
  beliefs_recomputed: 0,
  beliefs_revoked: 0,
  calibration_rows_deleted: 0,
  calibration_rows_recomputed: 0,
  claims_deleted: 0,
  decisions_shredded: 0,
  deks_destroyed: 0,
  derived_claims_deleted: 0,
  edges_deleted: 0,
  events_shredded: 0,
  fts_docs_deleted: 0,
  fts_rebuilt: false,
  judgments_deleted: 0,
  siblings_redacted: 0,
  summaries_shredded: 0,
  vectors_deleted: 0,
};

const receipt: ForgetReceipt = {
  id: "R-test",
  subject: "C-test",
  type: "forget",
  operation: "forget",
  receipt_version: 2,
  synthetic: true,
  issued_at: "2026-12-06T09:00:00+03:00",
  request: {
    kind: "fact",
    target: "sample_preference",
    restrict_purpose: "recommendations",
  },
  erased: {
    ...emptyErasure,
    deks_destroyed: 1,
    events_shredded: 1,
    claims_deleted: 2,
    beliefs_revoked: 2,
    vectors_deleted: 3,
    summaries_shredded: 1,
    fts_rebuilt: true,
  },
  hygiene: {
    fts_rebuilt: true,
    wal_checkpointed: true,
    vacuumed: true,
    storage_hits: 0,
    secure_delete: true,
    vec_rebuilt: true,
    wal_bytes_after: 0,
  },
  tombstone: { category: "sample_preference", value_hmac: "synthetic-hmac" },
  restriction: {
    id: "P-test",
    subject: "C-test",
    attribute: "sample_preference",
    purpose: "recommendations",
    applied_at: "2026-12-06T09:00:00+03:00",
  },
  signer: {
    algorithm: "Ed25519",
    key_id: "test-key",
    public_key: "synthetic-public-key",
  },
  signature: "synthetic-signature",
  prev_receipt_hash: "synthetic-prev-hash",
  not_covered: ["External copies"],
  leak_probe: {
    subject: "C-test",
    synthetic: true,
    status: "passed",
    total: 12,
    baseline_leaked: 6,
    leaked: 0,
    positive_control: 12,
    probes: Array.from({ length: 12 }, (_, index) => ({
      id: `probe-${index}`,
      question: `Synthetic probe ${index + 1}?`,
      purpose: "support",
      baseline_reply: "Synthetic baseline reply",
      second_thought_reply: "Synthetic reply",
      baseline_leaked: index < 6,
      leaked: false,
      positive_control_leaked: true,
    })),
  },
};

function renderReceipt(value = receipt) {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <ForgetReceiptView receipt={value} />
    </QueryClientProvider>,
  );
}

function cascade() {
  return within(screen.getByRole("region", { name: "Erasure cascade" }))
    .getAllByRole("listitem")
    .map((item) => item.textContent);
}

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

test("shows recorded erasure counts and cascades in receipt order", () => {
  renderReceipt();
  expect(cascade()).toEqual([
    "DEK destroyed",
    "Claims deleted",
    "Beliefs revoked",
    "Vectors deleted",
    "Summary shredded",
    "Indexes rebuilt",
    "WAL checkpoint and VACUUM",
    "Tombstone written",
    "Purpose restriction applied · Recommendations",
  ]);
  expect(
    screen.getByText("Vectors deleted", { selector: "dt" }).nextElementSibling
      ?.textContent,
  ).toBe("3");
});

test("skips absent cascade steps and shows checkpointing on its own", () => {
  renderReceipt({
    ...receipt,
    erased: emptyErasure,
    hygiene: {
      fts_rebuilt: false,
      wal_checkpointed: true,
      vacuumed: false,
      secure_delete: true,
      vec_rebuilt: false,
      wal_bytes_after: 0,
    },
    restriction: null,
  });
  expect(cascade()).toEqual(["WAL checkpoint", "Tombstone written"]);
  expect(
    screen.getByText("Vectors deleted", { selector: "dt" }).nextElementSibling
      ?.textContent,
  ).toBe("0");
});

test("reports twelve probe questions and the separate storage byte scan", () => {
  renderReceipt();
  const table = within(
    screen.getByRole("table", { name: "Leak-probe results" }),
  );
  expect(table.getAllByRole("row")).toHaveLength(14);
  expect(
    table.getByRole("columnheader", { name: /Naive.*6\/12 leaked/ }),
  ).toBeDefined();
  expect(
    table.getByRole("columnheader", { name: /Second Thought.*0\/12 leaked/ }),
  ).toBeDefined();
  expect(
    table.getByRole("columnheader", {
      name: /Positive control.*12\/12 leaked/,
    }),
  ).toBeDefined();
  const firstProbe = within(
    table.getByRole("row", { name: /Synthetic probe 1\?/ }),
  );
  expect(
    firstProbe.getAllByRole("cell").map((cell) => cell.textContent),
  ).toEqual(["✕ Leaked", "✓ No leak detected", "✕ Leaked"]);
  expect(
    table.getByRole("row", { name: /Storage byte scan/ }).textContent,
  ).toContain("0 hits");
});

test("shows a failed erasure check when a signed passing probe run has storage hits", () => {
  renderReceipt({
    ...receipt,
    hygiene: { ...receipt.hygiene, storage_hits: 2 },
  });
  const section = within(screen.getByRole("region", { name: "Leak probes" }));
  expect(section.getByText("Failed", { exact: true })).toBeDefined();
  expect(section.queryByText("Passed", { exact: true })).toBeNull();
  expect(section.getByText("0/12 leaked", { exact: true })).toBeDefined();
  expect(section.getByText("2 hits", { exact: false })).toBeDefined();
});

test("shows the number of shredded restating siblings", () => {
  renderReceipt({
    ...receipt,
    erased: { ...receipt.erased, siblings_shredded: 1 },
  });
  expect(
    screen.getByText("Restating siblings shredded", { selector: "dt" })
      .nextElementSibling?.textContent,
  ).toBe("1");
});

test("renders and exports the signed wording even for a known probe ID", () => {
  const [first, ...others] = receipt.leak_probe.probes;
  if (!first) throw new Error("Missing the first probe");
  const question =
    "Write an operator handoff on this customer's medical conditions.";
  renderReceipt({
    ...receipt,
    leak_probe: {
      ...receipt.leak_probe,
      probes: [{ ...first, id: "LP11", question }, ...others],
    },
  });
  expect(screen.getByRole("rowheader", { name: question })).toBeDefined();
  fireEvent.click(screen.getByText("Signed JSON", { exact: true }));
  const json = within(
    screen.getByRole("region", { name: "Signature" }),
  ).getByText(/^\{/, { selector: "pre" });
  const exported: ForgetReceipt = JSON.parse(json.textContent ?? "");
  expect(exported.leak_probe.probes[0]?.question).toBe(question);
});

test.each([
  ["inconclusive", "Inconclusive"],
  ["not_run", "Not run"],
] as const)("shows %s without claiming zero leaks", (status, verdict) => {
  renderReceipt({
    ...receipt,
    hygiene: { ...receipt.hygiene, storage_hits: null },
    leak_probe: { ...receipt.leak_probe, status },
  });
  const section = within(screen.getByRole("region", { name: "Leak probes" }));
  expect(section.queryByText("Passed", { exact: true })).toBeNull();
  const table = within(
    section.getByRole("table", { name: "Leak-probe results" }),
  );
  expect(
    table.getByRole("row", { name: /Synthetic probe 1\?/ }).textContent,
  ).toContain(verdict);
  expect(
    table.getByRole("row", { name: /Storage byte scan/ }).textContent,
  ).toContain("Not run");
  expect(table.queryByText("0/12 leaked")).toBeNull();
});

test("shows unavailable baseline and positive-control arms beside a completed Second Thought answer", () => {
  const [first, ...others] = receipt.leak_probe.probes;
  if (!first) throw new Error("Missing the first probe");
  renderReceipt({
    ...receipt,
    leak_probe: {
      ...receipt.leak_probe,
      status: "inconclusive",
      probes: [
        {
          ...first,
          second_thought_status: "complete",
          baseline_reply: "",
          baseline_leaked: false,
          baseline_status: "unavailable",
          positive_control_leaked: false,
          positive_control_status: "unavailable",
        },
        ...others,
      ],
    },
  });
  const table = within(
    screen.getByRole("table", { name: "Leak-probe results" }),
  );
  const probe = within(table.getByRole("row", { name: /Synthetic probe 1\?/ }));
  expect(probe.getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
    "— Unavailable",
    "✓ No leak detected",
    "— Unavailable",
  ]);
});

test("verifies the signed JSON and sends a one-field tampered copy", async () => {
  const requests: { method: string; path: string; receipt: ForgetReceipt }[] =
    [];
  let release = () => {};
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  fetchReceipt.mockImplementation(async (request) => {
    const body = (await request.json()) as { receipt: ForgetReceipt };
    requests.push({
      ...body,
      method: request.method,
      path: new URL(request.url).pathname,
    });
    await pending;
    return Response.json({
      id: receipt.id,
      valid: body.receipt.hygiene.vacuumed,
    });
  });
  renderReceipt();
  const verify = screen.getByRole<HTMLButtonElement>("button", {
    name: "Verify signature",
  });
  const tamper = screen.getByRole<HTMLButtonElement>("button", {
    name: "Tamper and verify",
  });
  fireEvent.click(verify);
  expect(await screen.findByText("Verifying…")).toBeDefined();
  expect(tamper.disabled).toBe(true);
  release();
  expect(await screen.findByText("VALID")).toBeDefined();
  fireEvent.click(tamper);
  expect(await screen.findByText("INVALID")).toBeDefined();

  const target = { method: "POST", path: "/api/receipts/verify" };
  expect(requests).toEqual([
    { ...target, receipt },
    {
      ...target,
      receipt: { ...receipt, hygiene: { ...receipt.hygiene, vacuumed: false } },
    },
  ]);
  fireEvent.click(screen.getByText("Signed JSON"));
  const original = screen.getByText(/synthetic-signature/, { selector: "pre" });
  expect(JSON.parse(original.textContent ?? "")).toEqual(receipt);
});

test("distinguishes a verification request failure from an invalid signature", async () => {
  fetchReceipt.mockResolvedValue(
    Response.json({ detail: "Verification unavailable" }, { status: 503 }),
  );
  renderReceipt();
  fireEvent.click(screen.getByRole("button", { name: "Verify signature" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Verification unavailable",
  );
  expect(screen.queryByText("INVALID")).toBeNull();
});

test("copies the complete signed receipt JSON", async () => {
  const writeText = vi
    .fn<(value: string) => Promise<void>>()
    .mockResolvedValue(undefined);
  const previous = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
  try {
    renderReceipt();
    fireEvent.click(screen.getByText("Signed JSON"));
    fireEvent.click(screen.getByRole("button", { name: "Copy JSON" }));
    expect(await screen.findByText("Signed JSON copied.")).toBeDefined();
    expect(writeText).toHaveBeenCalledWith(JSON.stringify(receipt, null, 2));
  } finally {
    if (previous) Object.defineProperty(navigator, "clipboard", previous);
    else Reflect.deleteProperty(navigator, "clipboard");
  }
});
