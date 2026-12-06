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
  const files = page
    .getByRole("region", { name: "Customers" })
    .getByRole("link");
  await expect(files).toHaveCount(meta.customers.length);
  for (const [index, customer] of meta.customers.entries()) {
    await expect(files.nth(index)).toHaveAccessibleName(customer.name);
  }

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

test("case files and wide tables fit a 390 px viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const response = await page.request.get("/api/meta");
  const meta: components["schemas"]["MetaResponse"] = await response.json();
  const customer = meta.customers[0];
  if (!customer) throw new Error("Missing demo customer");
  for (const [path, title] of [
    ["/", "Memory that knows it might be wrong"],
    [`/c/${customer.id}`, customer.name],
    [`/me/${customer.id}`, "What do you remember about me?"],
    [`/graph/${customer.id}`, "Justification graph"],
    [`/log/${customer.id}`, "Ledger"],
    ["/calibration", "Calibration"],
    ["/eval", "Evaluation"],
    ["/about", "About"],
  ] as const) {
    await page.goto(path);
    await expect(
      page.getByRole("heading", { name: title, exact: true }),
    ).toBeVisible();
    if (path === "/eval" || path.startsWith("/log/")) {
      const table = page.getByRole("table", {
        name: path === "/eval" ? "Development metrics" : "Ledger events",
        exact: true,
      });
      await expect(table).toBeVisible();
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
    }
    if (path === "/") {
      await expect(
        page.getByRole("article", { name: "Exhibit A" }),
      ).toBeVisible();
    } else if (path.startsWith("/graph/")) {
      await expect(
        page.getByRole("region", { name: "Justification graph canvas" }),
      ).toBeVisible();
    } else if (path.startsWith("/me/")) {
      await expect(
        page.getByRole("heading", { name: "How we may use your data" }),
      ).toBeVisible();
    } else if (path === "/calibration") {
      await expect(
        page.getByRole("heading", { name: "Source reliability" }),
      ).toBeVisible();
    }
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(390);
  }
  expect(
    await page
      .getByRole("navigation", { name: "Main" })
      .getByRole("link", { name: "About" })
      .evaluate((element) => element.getBoundingClientRect().height),
  ).toBeGreaterThanOrEqual(44);
});
