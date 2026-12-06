import { expect, test } from "@playwright/test";
import type { components } from "@/shared/api/schema";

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
});
