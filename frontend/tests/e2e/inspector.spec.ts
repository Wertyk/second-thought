import { readFile } from "node:fs/promises";
import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

type Schema = components["schemas"];

test("refreshes calibration after Confirm and Correct, then reviews forgetting and exports provenance", async ({
  page,
}, { project }) => {
  test.skip(
    project.metadata.engine !== "fake",
    "pins the fake engine's UI fixtures",
  );
  await page.setViewportSize({ width: 1280, height: 720 });
  expect((await page.request.post("/api/session/reset")).ok()).toBe(true);
  const meta: Schema["MetaResponse"] = await (
    await page.request.get("/api/meta")
  ).json();
  const refund = meta.suggestions?.find(({ id }) => id === "T2");
  if (!refund) throw new Error("Missing the refund demo turn");
  const subject = refund.subject;
  const subjectPath = `/api/subjects/${subject}`;
  const inspectorPath = `${subjectPath}/inspector`;
  // Give the name a source that FakeEngine reports on the calibration page.
  const seededName = await page.request.post("/api/events", {
    data: {
      subject,
      channel: "whatsapp",
      verified: true,
      fields: { preferred_name: "Synthetic customer" },
    },
  });
  expect(seededName.ok()).toBe(true);

  const waitForResponse = async (
    path: string,
    method: "GET" | "POST" | "DELETE",
  ) => {
    const response = await page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === path &&
        response.request().method() === method,
    );
    expect(
      response.ok(),
      `${method} ${path} returned ${response.status()}`,
    ).toBe(true);
    return response;
  };
  const openInspector = () =>
    page.getByRole("link", { name: "Memory inspector" }).click();
  const openCalibration = () =>
    page.getByRole("link", { name: "Calibration", exact: true }).click();
  const backToChat = () =>
    page.getByRole("link", { name: "Back to chat" }).click();
  const observations = (source: string) =>
    page
      .getByRole("region", { name: "Source reliability" })
      .getByRole("row")
      .filter({
        has: page.getByRole("rowheader", { name: source, exact: true }),
      })
      .getByRole("cell")
      .last();
  const refundTurn = () =>
    page.getByRole("button", { name: refund.text, exact: true }).click();

  await page.goto(`/c/${subject}`);
  await openCalibration();
  const whatsappBefore = Number(await observations("Whatsapp").textContent());
  const emailBefore = Number(await observations("Email").textContent());
  await page.goBack();

  await refundTurn();
  const chatReceipt = page
    .getByRole("region", { name: "Second Thought", exact: true })
    .getByRole("region", { name: "Reliance receipt", exact: true });
  await expect(chatReceipt.getByText("Gold", { exact: true })).toBeVisible();

  await openInspector();
  await expect(page).toHaveTitle(/Second Thought/);
  await expect(
    page.getByRole("heading", { name: "What do you remember about me?" }),
  ).toBeVisible();
  const identity = page.getByRole("region", { name: "Identity", exact: true });
  const name = identity.getByRole("article", { name: "Preferred name" });
  await expect(
    identity.getByRole("heading", { name: "Identity" }),
  ).toBeInViewport({ ratio: 1 });
  await expect(
    name.getByRole("button", { name: "Forget", exact: true }),
  ).toBeInViewport({ ratio: 1 });
  await expect(
    name.getByRole("button", { name: "Restrict", exact: true }),
  ).toBeInViewport({ ratio: 1 });
  await expect(name.getByTestId("opinion-bar")).toBeInViewport({ ratio: 1 });

  await Promise.all([
    waitForResponse(`${subjectPath}/beliefs/preferred_name/confirm`, "POST"),
    waitForResponse(inspectorPath, "GET"),
    waitForResponse("/api/calibration", "GET"),
    name.getByRole("button", { name: "Confirm", exact: true }).click(),
  ]);
  await expect(name.getByText("Confirmed.")).toBeVisible();
  await openCalibration();
  await expect(observations("Whatsapp")).toHaveText(String(whatsappBefore + 1));
  await expect(
    page.getByRole("img", { name: /Reliability diagram/ }),
  ).toBeVisible();
  await page.goBack();

  const loyalty = page.getByRole("article", { name: "Loyalty tier" });
  await loyalty.getByRole("button", { name: "Correct" }).click();
  const correct = page.getByRole("dialog", { name: "Correct Loyalty tier" });
  const newValue = correct.getByRole("textbox", { name: "New value" });
  await expect(newValue).toHaveValue("Gold");
  await newValue.fill("Silver");
  await Promise.all([
    waitForResponse(`${subjectPath}/beliefs/loyalty_tier/correct`, "POST"),
    waitForResponse(inspectorPath, "GET"),
    waitForResponse("/api/calibration", "GET"),
    correct.getByRole("button", { name: "Save correction" }).click(),
  ]);
  await expect(loyalty.getByText("Silver", { exact: true })).toBeVisible();
  const previous = loyalty.getByRole("list", { name: "Previous values" });
  await expect(previous.getByText("Gold", { exact: true })).toBeVisible();
  await expect(previous.getByText("SUPERSEDED")).toBeVisible();
  await openCalibration();
  await expect(observations("Email")).toHaveText(String(emailBefore + 1));
  await page.goBack();

  // Receipts describe their own turns. A new turn uses the corrected value.
  await backToChat();
  await expect(chatReceipt.getByText("Gold", { exact: true })).toBeVisible();
  await refundTurn();
  await expect(chatReceipt.getByText("Silver", { exact: true })).toBeVisible();
  await openInspector();

  await loyalty.getByRole("button", { name: "Restrict", exact: true }).click();
  const support = loyalty.getByRole("checkbox", { name: "Restrict Support" });
  const [applied] = await Promise.all([
    waitForResponse(`${subjectPath}/restrict`, "POST"),
    support.click(),
  ]);
  const restriction: Schema["RestrictionResponse"] = await applied.json();
  await expect(support).toBeChecked();
  await expect(
    loyalty
      .getByRole("list", { name: "Allowed purposes" })
      .getByText("Support"),
  ).toHaveCount(0);

  await backToChat();
  await refundTurn();
  await expect(
    chatReceipt.getByText(/1 restricted · 0 forgotten/),
  ).toBeVisible();
  await openInspector();
  await loyalty
    .getByRole("button", { name: "Restrict (1)", exact: true })
    .click();
  await Promise.all([
    waitForResponse(
      `${subjectPath}/restrict/${restriction.restriction.id}`,
      "DELETE",
    ),
    support.click(),
  ]);
  await expect(support).not.toBeChecked();
  await expect(
    loyalty
      .getByRole("list", { name: "Allowed purposes" })
      .getByText("Support"),
  ).toBeVisible();

  const health = page.getByRole("region", { name: "Health & sensitive" });
  const [previewResponse] = await Promise.all([
    waitForResponse(`${subjectPath}/forget/preview`, "POST"),
    health.getByRole("button", { name: "Forget category" }).click(),
  ]);
  const preview: Schema["ForgetPreview"] = await previewResponse.json();
  expect(preview.request).toMatchObject({
    kind: "category",
    target: "Health & sensitive",
  });
  const forget = page.getByRole("dialog", {
    name: "Forget Health & sensitive",
  });
  await expect(
    forget.getByRole("heading", { name: "Blast radius" }),
  ).toBeVisible();
  await expect(
    forget.getByText("Vectors deleted").locator("..").locator("dd"),
  ).toHaveText("3");
  const beforeForget: Schema["InspectorResponse"] = await (
    await page.request.get(inspectorPath)
  ).json();
  expect(beforeForget.revoked).toEqual([]);

  const [erasure] = await Promise.all([
    waitForResponse(`${subjectPath}/forget`, "POST"),
    forget.getByRole("button", { name: "Confirm forgetting" }).click(),
  ]);
  const { receipt }: Schema["ForgetResponse"] = await erasure.json();
  const receiptLink = health.getByRole("link", {
    name: `View receipt ${receipt.id}`,
  });
  await expect(health.getByText(/Forgotten/)).toBeVisible();
  await expect(health.getByText(/diabet/i)).toHaveCount(0);

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Export my memory (JSON)" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe(
    `second-thought-memory-${subject}.json`,
  );
  const contents = await readFile(await download.path(), "utf8");
  const prov = JSON.parse(contents);
  for (const section of ["entity", "activity", "agent", "wasDerivedFrom"]) {
    expect(Object.keys(prov[section]).length).toBeGreaterThan(0);
  }
  expect(contents).not.toMatch(/diabet/i);

  await receiptLink.click();
  await expect(page).toHaveURL(new RegExp(`/receipts/${receipt.id}$`));
  await expect(page).toHaveTitle(/Second Thought/);
  await expect(
    page.getByRole("heading", { name: "Forget receipt" }),
  ).toBeVisible();
});

test("confirms and corrects real memory, updates source calibration, applies and lifts a restriction, and downloads provenance", async ({
  page,
}, { project }) => {
  test.skip(project.metadata.engine !== "real", "requires the seeded ledger");
  const meta: Schema["MetaResponse"] = await (
    await page.request.get("/api/meta")
  ).json();
  const refund = meta.suggestions?.find(({ id }) => id === "T2");
  if (!refund) throw new Error("Missing the refund demo turn");
  const { subject } = refund;
  const path = `/api/subjects/${subject}`;
  expect(
    (
      await page.request.post("/api/events", {
        data: {
          subject,
          channel: "whatsapp",
          verified: true,
          fields: { preferred_name: "Synthetic customer" },
        },
      })
    ).ok(),
  ).toBe(true);
  const written = (suffix: string, method = "POST") =>
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === path + suffix &&
        response.request().method() === method &&
        response.ok(),
    );
  const calibration = page.getByRole("link", {
    name: "Calibration",
    exact: true,
  });
  const count = (source: string) =>
    page
      .getByRole("rowheader", { name: source, exact: true })
      .locator("..")
      .getByRole("cell")
      .last();
  const whatsapp = count("Customer/whatsapp/channel match");
  const email = count("Customer/email/none");
  const visitInspector = () =>
    page.getByRole("link", { name: "Memory inspector" }).click();
  const chat = () => page.getByRole("link", { name: "Back to chat" }).click();
  const runRefund = () =>
    page.getByRole("button", { name: refund.text, exact: true }).click();
  const receipt = page
    .getByRole("region", { name: "Second Thought", exact: true })
    .getByRole("region", { name: "Reliance receipt" });

  await page.goto(`/c/${subject}`);
  await calibration.click();
  await expect(whatsapp).toHaveText("0");
  await expect(email).toHaveText("0");
  await page.goBack();
  await runRefund();
  await expect(receipt.getByText("Gold", { exact: true })).toBeVisible();

  await visitInspector();
  const name = page
    .getByRole("article", { name: "Preferred name", exact: true })
    .filter({ hasText: "Synthetic customer" });
  await Promise.all([
    written("/beliefs/preferred_name/confirm"),
    name.getByRole("button", { name: "Confirm", exact: true }).click(),
  ]);
  await expect(name.getByText("Confirmed.")).toBeVisible();
  await calibration.click();
  await expect(whatsapp).toHaveText("1");
  await expect(
    page.getByRole("img", { name: /Reliability diagram/ }),
  ).toBeVisible();
  await page.goBack();

  const loyalty = page.getByRole("article", {
    name: "Loyalty tier",
    exact: true,
  });
  await loyalty.getByRole("button", { name: "Correct" }).click();
  const dialog = page.getByRole("dialog", { name: "Correct Loyalty tier" });
  const newValue = dialog.getByRole("textbox", { name: "New value" });
  await expect(newValue).toHaveValue("Gold");
  await newValue.fill("Silver");
  await Promise.all([
    written("/beliefs/loyalty_tier/correct"),
    dialog.getByRole("button", { name: "Save correction" }).click(),
  ]);
  await expect(loyalty.getByText("Silver", { exact: true })).toBeVisible();
  const previous = loyalty.getByRole("list", { name: "Previous values" });
  await expect(previous.getByText("Gold", { exact: true })).toBeVisible();
  await expect(previous.getByText("SUPERSEDED")).toBeVisible();
  await calibration.click();
  await expect(email).toHaveText("1");
  await page.goBack();

  await chat();
  await expect(receipt.getByText("Gold", { exact: true })).toBeVisible();
  await runRefund();
  await expect(receipt.getByText("Silver", { exact: true })).toBeVisible();
  await visitInspector();
  await loyalty.getByRole("button", { name: "Restrict", exact: true }).click();
  const support = loyalty.getByRole("checkbox", { name: "Restrict Support" });
  const [applied] = await Promise.all([written("/restrict"), support.click()]);
  const { restriction }: Schema["RestrictionResponse"] = await applied.json();
  await expect(support).toBeChecked();
  await chat();
  await runRefund();
  await expect(receipt.getByText("2 restricted · 0 forgotten")).toBeVisible();
  await visitInspector();
  await loyalty
    .getByRole("button", { name: "Restrict (1)", exact: true })
    .click();
  await Promise.all([
    written(`/restrict/${restriction.id}`, "DELETE"),
    support.click(),
  ]);
  await expect(support).not.toBeChecked();

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Export my memory (JSON)" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe(
    `second-thought-memory-${subject}.json`,
  );
  const prov = JSON.parse(await readFile(await download.path(), "utf8"));
  for (const section of ["entity", "activity", "agent", "wasDerivedFrom"]) {
    expect(Object.keys(prov[section]).length).toBeGreaterThan(0);
  }
});
