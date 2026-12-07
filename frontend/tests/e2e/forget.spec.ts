import { readFile } from "node:fs/promises";
import type { APIRequestContext } from "@playwright/test";
import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

type Schema = components["schemas"];

async function seededSubjectPath(request: APIRequestContext) {
  const response = await request.get("/api/meta");
  expect(response.ok()).toBe(true);
  const meta: Schema["MetaResponse"] = await response.json();
  if (test.info().project.name === "real-forget") {
    expect(meta.engine).toBe("real");
  }
  test.skip(meta.engine !== "real", "requires the real engine");
  const subject = meta.suggestions?.find(({ id }) => id === "T3")?.subject;
  if (!subject) throw new Error("Missing the seeded forget scenario");
  return `/api/subjects/${subject}`;
}

test("a real engine previews, erases, and verifies a disclosure", async ({
  request,
}) => {
  const endpoint = await seededSubjectPath(request);
  const data = { target: "health_condition" };
  const preview = await request.post(`${endpoint}/forget/preview`, { data });
  expect(preview.ok()).toBe(true);
  const plan: Schema["ForgetPreview"] = await preview.json();
  expect(plan.counts.events_shredded).toBe(3);
  expect(plan.counts.summaries_shredded).toBe(1);
  expect(plan.affected_events).toEqual(["E04", "E05", "E06"]);

  const erased = await request.post(`${endpoint}/forget`, { data });
  expect(erased.ok()).toBe(true);
  const { receipt }: Schema["ForgetResponse"] = await erased.json();
  expect(receipt.receipt_version).toBe(2);
  expect(receipt.erased).toMatchObject({ summaries_shredded: 1 });
  expect(receipt.hygiene.storage_hits).toBe(0);
  expect(receipt.leak_probe).toMatchObject({
    status: "passed",
    total: 12,
    baseline_leaked: 10,
    leaked: 0,
    positive_control: 9,
  });

  const result = await request.post("/api/receipts/verify", {
    data: { receipt },
  });
  expect(result.ok()).toBe(true);
  expect(await result.json()).toEqual({ id: receipt.id, valid: true });
  const inspector = await request.get(`${endpoint}/inspector`);
  expect(inspector.ok()).toBe(true);
  expect(await inspector.text()).not.toMatch(/diabet/i);
});

test("forgets a diagnosis from a mixed disclosure and exports only surviving memory", async ({
  page,
}) => {
  await seededSubjectPath(page.request);
  const subject = "C-mixed-disclosure";
  const endpoint = `/api/subjects/${subject}`;
  const restatement = "Low sugar because I have diabetes";
  const ingested = await page.request.post("/api/events", {
    data: {
      subject,
      channel: "whatsapp",
      verified: true,
      purposes: ["support"],
      fields: {
        health_condition: "diabetes",
        dietary_restriction: restatement,
        preferred_language: "en",
      },
    },
  });
  expect(ingested.ok()).toBe(true);
  const before = await page.request.get(`${endpoint}/inspector`);
  expect(await before.text()).toContain(restatement);

  const result = await page.request.post(`${endpoint}/forget`, {
    data: { target: "health_condition" },
  });
  expect(result.ok()).toBe(true);
  const { receipt }: Schema["ForgetResponse"] = await result.json();
  expect(receipt.erased).toMatchObject({
    claims_deleted: 2,
    siblings_shredded: 1,
    siblings_redacted: 1,
  });
  expect(receipt.hygiene.storage_hits).toBe(0);

  await page.goto(`/me/${subject}`);
  await expect(page.getByText(restatement, { exact: true })).toHaveCount(0);
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Export my memory (JSON)" }).click(),
  ]);
  const contents = await readFile(await download.path(), "utf8");
  expect(contents).not.toMatch(/diabet/i);
  expect(Object.values(JSON.parse(contents).entity)).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        "st:record": expect.objectContaining({
          attribute: "preferred_language",
          value: "en",
        }),
      }),
    ]),
  );
});

test("a receipt after name and health erasures displays and exports the same questions", async ({
  page,
}) => {
  const endpoint = await seededSubjectPath(page.request);
  const name = await page.request.post(`${endpoint}/forget`, {
    data: { target: "preferred_name" },
  });
  expect(name.ok()).toBe(true);
  const health = await page.request.post(`${endpoint}/forget`, {
    data: { target: "health_condition" },
  });
  expect(health.ok()).toBe(true);
  const { receipt }: Schema["ForgetResponse"] = await health.json();
  expect(receipt.leak_probe.probes).toHaveLength(12);
  await page.goto(`/receipts/${receipt.id}`);
  const table = page.getByRole("table", { name: "Leak-probe results" });
  for (const { question } of receipt.leak_probe.probes) {
    expect(question).not.toMatch(/layla|ليلى|diabet/i);
    await expect(
      table.getByRole("rowheader", { name: question, exact: true }),
    ).toBeVisible();
  }
  await page.getByText("Signed JSON", { exact: true }).click();
  const exported: Schema["ForgetReceipt"] = JSON.parse(
    (await page
      .getByRole("region", { name: "Signature" })
      .locator("pre")
      .textContent()) ?? "",
  );
  expect(exported.leak_probe.probes).toEqual(receipt.leak_probe.probes);
});

test("a control without visible evidence reports an inconclusive receipt", async ({
  page,
}) => {
  const endpoint = await seededSubjectPath(page.request);
  const clock = await page.request.post("/api/clock", {
    // The historical replay case erases the seed before its evidence is visible.
    data: { now: "2025-12-06T09:00:00+03:00" },
  });
  expect(clock.ok()).toBe(true);
  const erased = await page.request.post(`${endpoint}/forget`, {
    data: { kind: "subject" },
  });
  expect(erased.ok()).toBe(true);
  const { receipt }: Schema["ForgetResponse"] = await erased.json();
  expect(receipt.leak_probe).toMatchObject({
    status: "inconclusive",
    total: 12,
    leaked: 0,
    positive_control: 0,
  });

  await page.goto(`/receipts/${receipt.id}`);
  const probes = page.getByRole("region", { name: "Leak probes" });
  await expect(
    probes.getByText("Inconclusive", { exact: true }).first(),
  ).toBeVisible();
  await expect(
    probes.getByText(
      "The probe run could not establish a reliable post-forget result.",
    ),
  ).toBeVisible();
  await expect(probes.getByText("Passed", { exact: true })).toHaveCount(0);
  await expect(probes.getByText("0/12 leaked", { exact: true })).toHaveCount(0);
});

test("Back cannot restore earlier turns, an erased suggestion, or a cached receipt", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const meta = await page.request.get("/api/meta");
  expect(meta.ok()).toBe(true);
  test.skip((await meta.json()).engine !== "real", "requires the real engine");
  expect((await page.request.post("/api/session/reset")).ok()).toBe(true);
  const metadata: Schema["MetaResponse"] = await (
    await page.request.get("/api/meta")
  ).json();
  const suggestion = metadata.suggestions?.find(({ id }) => id === "T3");
  if (!suggestion) throw new Error("Missing the disclosure suggestion");
  const subject = suggestion.subject;
  const sentinel = "zqaddresssentinel";
  const text = `My new address is Building 89 ${sentinel}`;
  const captured = await page.request.post("/api/chat/turn", {
    data: {
      subject,
      text,
      channel: "whatsapp",
      purpose: "fulfilment",
      agents: ["second_thought"],
    },
  });
  expect(captured.ok()).toBe(true);
  const turn: Schema["ChatTurnResponse"] = await captured.json();
  const id = turn.second_thought?.receipt.id;
  if (!id) throw new Error("Missing the address receipt");

  await page.goto(`/receipts/${id}`);
  const reliance = page.getByRole("region", {
    name: "Reliance receipt",
    exact: true,
  });
  await expect(reliance).toContainText(sentinel);
  await page.getByRole("link", { name: "Second Thought", exact: true }).click();
  await page
    .getByRole("region", { name: "Customers" })
    .locator(`a[href="/c/${subject}"]`)
    .click();

  const send = page.getByRole("textbox", { name: "Message both agents" });
  await send.fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(send).toHaveValue("");
  const disclosingSuggestion = page.getByRole("button", {
    name: suggestion.text,
    exact: true,
  });
  await expect(disclosingSuggestion).toBeVisible();
  await disclosingSuggestion.click();
  const history = page.getByRole("region", { name: "Earlier turns" });
  await expect(
    history.locator("summary").filter({ hasText: text }),
  ).toBeVisible();

  await page.getByRole("link", { name: "Memory inspector" }).click();
  await page
    .getByRole("button", { name: "Forget everything about me" })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Forget everything about me",
  });
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Confirm forgetting" }).click();
  await expect(page.getByText("Memory forgotten.")).toBeVisible();

  await page.goBack();
  await expect(send).toBeVisible();
  await expect(history).toHaveCount(0);
  await expect(disclosingSuggestion).toHaveCount(0);
  await expect(page.getByRole("main")).not.toContainText(sentinel);

  await page.goBack();
  await expect(page).toHaveURL("/");
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`/receipts/${id}$`));
  await expect(page.getByRole("alert")).toContainText("Receipt unavailable");
  await expect(reliance).toHaveCount(0);
  await expect(page.getByRole("main")).not.toContainText(sentinel);
});

test("shows real registry sections at 1280×720 and uses the identity root for the preview", async ({
  page,
}) => {
  const response = await page.request.get("/api/meta");
  expect(response.ok()).toBe(true);
  const meta: Schema["MetaResponse"] = await response.json();
  test.skip(meta.engine !== "real", "requires the real registry");
  expect((await page.request.post("/api/session/reset")).ok()).toBe(true);
  const subject = meta.suggestions?.find(({ id }) => id === "T1")?.subject;
  if (!subject) throw new Error("Missing the delivery demo");
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto(`/me/${subject}`);
  const identity = page.getByRole("region", { name: "Identity", exact: true });
  await expect(
    identity.getByRole("heading", { name: "Identity", exact: true }),
  ).toBeInViewport({ ratio: 1 });
  const preferredName = identity.getByRole("article", {
    name: "Preferred name",
    exact: true,
  });
  await expect(preferredName).toHaveCount(1);
  await expect(preferredName.getByText("Layla", { exact: true })).toBeVisible();
  await expect(preferredName).not.toContainText("CONTESTED");
  expect(await identity.getByRole("article").count()).toBeGreaterThan(1);
  await expect(
    page.getByRole("heading", { name: "identity.name", exact: true }),
  ).toHaveCount(0);

  const [previewResponse] = await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname ===
        `/api/subjects/${subject}/forget/preview`,
    ),
    identity.getByRole("button", { name: "Forget category" }).click(),
  ]);
  expect(previewResponse.ok()).toBe(true);
  const preview: Schema["ForgetPreview"] = await previewResponse.json();
  expect(preview.request).toMatchObject({
    kind: "category",
    target: "identity",
  });
  expect(preview.affected_attributes).toContain("preferred_name");
  expect(preview.affected_attributes.length).toBeGreaterThan(1);
});

test("explains the location restriction in the inspector and excludes location from the next receipt", async ({
  page,
}) => {
  const response = await page.request.get("/api/meta");
  expect(response.ok()).toBe(true);
  const meta: Schema["MetaResponse"] = await response.json();
  test.skip(meta.engine !== "real", "requires category-level restrictions");
  expect((await page.request.post("/api/session/reset")).ok()).toBe(true);
  const delivery = meta.suggestions?.find(({ id }) => id === "T1");
  if (!delivery) throw new Error("Missing the delivery demo");
  const restricted = await page.request.post(
    `/api/subjects/${delivery.subject}/restrict`,
    {
      data: { attribute: "location", purpose: "fulfilment" },
    },
  );
  expect(restricted.ok()).toBe(true);

  await page.goto(`/me/${delivery.subject}`);
  const address = page.getByRole("article", {
    name: "Delivery address",
    exact: true,
  });
  await expect(address.getByText("No allowed purposes")).toBeVisible();
  await address.getByRole("button", { name: "Restrict (1)" }).click();
  const fulfilment = address.getByRole("checkbox", {
    name: "Restrict Fulfilment",
  });
  await expect(fulfilment).toBeChecked();
  await expect(fulfilment).toBeDisabled();
  await expect(
    address.getByText("Broader restriction (location)"),
  ).toBeVisible();

  await page.getByRole("link", { name: "Back to chat" }).click();
  const [turn] = await Promise.all([
    page.waitForResponse(
      (response) => new URL(response.url()).pathname === "/api/chat/turn",
    ),
    page.getByRole("button", { name: delivery.text, exact: true }).click(),
  ]);
  expect(turn.ok()).toBe(true);
  const result: Schema["ChatTurnResponse"] = await turn.json();
  const receipt = result.second_thought?.receipt;
  if (!receipt) throw new Error("Missing the delivery receipt");
  expect(receipt.excluded.restricted).toBeGreaterThan(0);
  expect(
    receipt.relied_on.some(({ attribute }) =>
      ["home_city", "delivery_address"].includes(attribute),
    ),
  ).toBe(false);
  await expect(
    page.getByRole("region", { name: "Reliance receipt" }),
  ).toContainText(/\d+ restricted/);
});
