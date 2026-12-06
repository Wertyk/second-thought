import { expect, test } from "@playwright/test";
import type { components } from "@/shared/api/schema";

test("the built SPA renders live demo metadata and supports a direct route", async ({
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
  await expect(page.getByText(meta.engine, { exact: true })).toBeVisible();
  await expect(page.locator("time")).toHaveText(meta.now);
  await expect(
    page.getByRole("region", { name: "Customers" }).getByRole("listitem"),
  ).toHaveText(meta.customers.map((customer) => customer.name));

  await page.goto("/about");
  await expect(page.getByRole("heading", { name: "About" })).toBeVisible();
  await expect(page).toHaveTitle(/Second Thought/);
});
