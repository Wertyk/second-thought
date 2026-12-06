import type { components } from "@/shared/api/schema";
import { demoClock, usd } from "@/shared/lib/format";
import { expect, test } from "./support/test";

test("the built SPA renders demo metadata and supports a direct route", async ({
  page,
}) => {
  const [response] = await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/meta" &&
        response.request().method() === "GET",
    ),
    page.goto("/"),
  ]);

  expect(response.ok()).toBe(true);
  const meta: components["schemas"]["MetaResponse"] = await response.json();

  await expect(page).toHaveTitle(/Second Thought/);
  await expect(page.getByText(meta.llm_mode, { exact: true })).toBeVisible();
  await expect(page.locator("time")).toHaveText(demoClock(meta.now));
  if (
    meta.llm_mode === "live" ||
    (meta.llm_mode === "replay" && meta.replay_miss === "live")
  ) {
    await expect(
      page.getByText(usd(meta.daily_budget_remaining_usd), { exact: true }),
    ).toBeVisible();
  } else {
    await expect(page.getByText("Daily budget remaining:")).toHaveCount(0);
    if (
      meta.llm_mode === "replay" &&
      (meta.replay_miss === "offline" || meta.replay_miss === "error")
    ) {
      await expect(
        page.getByText("Recorded responses (no live model spend)"),
      ).toBeVisible();
    }
    if (meta.llm_mode === "offline") {
      await expect(
        page.getByText("Deterministic rules (no live model spend)"),
      ).toBeVisible();
    }
  }
  await expect(
    page.getByRole("region", { name: "Customers" }).getByRole("listitem"),
  ).toHaveText(meta.customers.map((customer) => customer.name));

  await page.goto("/about");
  await expect(page.getByRole("heading", { name: "About" })).toBeVisible();
  await expect(page).toHaveTitle(/Second Thought/);
});

test("resets the demo from the landing page and refetches session metadata", async ({
  page,
}) => {
  await page.goto("/");
  const responds = (path: string, method: string) =>
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === path &&
        response.request().method() === method &&
        response.ok(),
    );
  const reset = page.getByRole("button", { name: "Reset demo" });
  await expect(reset).toBeEnabled();
  const [resetResponse, metaResponse] = await Promise.all([
    responds("/api/session/reset", "POST"),
    responds("/api/meta", "GET"),
    reset.click(),
  ]);
  const result: components["schemas"]["ResetResponse"] =
    await resetResponse.json();
  const meta: components["schemas"]["MetaResponse"] = await metaResponse.json();
  expect(meta.now).toBe(result.now);
  await expect(page.locator("time")).toHaveText(demoClock(result.now));
});
