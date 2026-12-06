import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

type Schema = components["schemas"];

test("revisits ledger rows after forgetting and follows their signed receipt", async ({
  page,
}, { project }) => {
  test.skip(
    project.metadata.engine !== "real",
    "requires ledger event provenance",
  );
  const meta: Schema["MetaResponse"] = await (
    await page.request.get("/api/meta")
  ).json();
  const suggestion = meta.suggestions?.find(({ id }) => id === "T3");
  if (!suggestion) throw new Error("Missing the forget demo turn");
  const { subject, text } = suggestion;
  const sentinel = "syntheticledgerhealthsentinel";
  const created = await page.request.post("/api/events", {
    data: {
      subject,
      channel: "whatsapp",
      fields: { health_condition: sentinel },
    },
  });
  expect(created.ok()).toBe(true);
  const { event }: Schema["EventResponse"] = await created.json();

  await page.goto(`/c/${subject}`);
  const openLedger = () =>
    page.getByRole("link", { name: "Event ledger" }).click();
  await openLedger();
  const table = page.getByRole("table", { name: "Ledger events" });
  const row = table.getByRole("row").filter({
    has: page.getByRole("rowheader", { name: event.id, exact: true }),
  });
  await expect(row.getByText(sentinel, { exact: false })).toBeVisible();
  const seededRow = table.getByRole("row").filter({
    has: page.getByRole("rowheader", { name: "E04", exact: true }),
  });
  await expect(seededRow.getByText("Payload destroyed")).toHaveCount(0);
  await page.getByRole("link", { name: "Back to chat" }).click();
  await page.getByRole("button", { name: text, exact: true }).click();
  await page
    .getByRole("button", { name: "Confirm forgetting", exact: true })
    .click();
  const chatReceipt = page.getByRole("link", {
    name: "View signed forget receipt",
  });
  const href = await chatReceipt.getAttribute("href");
  expect(href).toMatch(/^\/receipts\/.+/);
  await openLedger();
  for (const erased of [row, seededRow]) {
    await expect(erased.getByText("Payload destroyed")).toBeVisible();
    await expect(
      erased.getByRole("link", { name: "View forget receipt" }),
    ).toHaveAttribute("href", href ?? "");
  }
  await expect(page.getByText(sentinel, { exact: false })).toHaveCount(0);
  await row.getByRole("link", { name: "View forget receipt" }).click();
  await expect(
    page.getByRole("heading", { name: "Forget receipt" }),
  ).toBeVisible();
  await page.goBack();
  await page.reload();
  await expect(row.getByText("Payload destroyed")).toBeVisible();
  await expect(page.getByText(sentinel, { exact: false })).toHaveCount(0);
});
