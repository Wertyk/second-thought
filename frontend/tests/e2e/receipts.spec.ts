import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

type Schema = components["schemas"];

test.use({ viewport: { width: 1280, height: 720 }, reducedMotion: "reduce" });

test("verifies the forget receipt signature and rejects a tampered copy", async ({
  page,
}) => {
  expect((await page.request.post("/api/session/reset")).ok()).toBe(true);
  const metaResponse = await page.request.get("/api/meta");
  expect(metaResponse.ok()).toBe(true);
  const meta: Schema["MetaResponse"] = await metaResponse.json();
  const subject = meta.suggestions?.find(({ id }) => id === "T2")?.subject;
  if (!subject) throw new Error("Missing the demo customer");

  const forget = await page.request.post(`/api/subjects/${subject}/forget`, {
    data: {
      kind: "fact",
      target: "health_condition",
      restrict_purpose: "recommendations",
    } satisfies Schema["ForgetRequest"],
  });
  expect(forget.ok()).toBe(true);
  const { receipt }: Schema["ForgetResponse"] = await forget.json();
  await page.goto(`/receipts/${receipt.id}`);

  await expect(page).toHaveTitle(/Second Thought/);
  await expect(
    page.getByRole("heading", { name: "Forget receipt" }),
  ).toBeVisible();
  const verify = page.getByRole("button", { name: "Verify signature" });
  await expect(verify).toBeInViewport({ ratio: 1 });
  const table = page.getByRole("table", { name: "Leak-probe results" });
  await expect(table.getByRole("row")).toHaveCount(14);
  await expect(
    table.getByRole("columnheader", { name: /Second Thought.*0\/12 leaked/ }),
  ).toBeVisible();

  const sendVerification = async (control: string) => {
    const [response] = await Promise.all([
      page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === "/api/receipts/verify" &&
          response.request().method() === "POST",
      ),
      page.getByRole("button", { name: control }).click(),
    ]);
    expect(response.ok()).toBe(true);
    return response;
  };
  const original = await sendVerification("Verify signature");
  expect(await original.json()).toMatchObject({ id: receipt.id, valid: true });
  await expect(page.getByText("VALID", { exact: true })).toBeVisible();

  const tampered = await sendVerification("Tamper and verify");
  expect(await tampered.json()).toMatchObject({ id: receipt.id, valid: false });
  expect(tampered.request().postDataJSON()).toEqual({
    receipt: {
      ...receipt,
      hygiene: { ...receipt.hygiene, vacuumed: !receipt.hygiene.vacuumed },
    },
  });
  await expect(page.getByText("INVALID", { exact: true })).toBeVisible();

  const counts = page.locator('dl[aria-label="Erasure counts"]');
  await expect(counts.locator("dt")).toHaveCount(8);
  for (const [width, columns] of [
    [1280, 4],
    [1440, 4],
    [390, 2],
  ] as const) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 720 });
    const rowSizes = await counts.evaluate((grid) => {
      const rows = new Map<number, number>();
      for (const tile of grid.children) {
        const { top } = tile.getBoundingClientRect();
        rows.set(top, (rows.get(top) ?? 0) + 1);
      }
      return [...rows.values()];
    });
    expect(rowSizes, `erasure tiles at ${width} px`).toEqual(
      Array(8 / columns).fill(columns),
    );
  }

  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBe(390);
  const signature = page.getByRole("region", { name: "Signature" });
  await signature.getByText("Signed JSON", { exact: true }).click();
  await expect(signature.locator("pre")).toBeVisible();
  expect(
    await signature.evaluate((panel) => panel.scrollWidth <= panel.clientWidth),
  ).toBe(true);
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBe(390);
  expect(
    await table.evaluate((element) => {
      const box = element.parentElement;
      return Boolean(
        box &&
          box.scrollWidth > box.clientWidth &&
          getComputedStyle(box).overflowX === "auto",
      );
    }),
  ).toBe(true);
});
