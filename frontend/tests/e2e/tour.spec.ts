import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

test.use({ viewport: { width: 1280, height: 720 } });

test("walks all six guided steps and resumes mid-tour after reload", async ({
  page,
}, { project }) => {
  test.setTimeout(120_000);
  const metadata = await page.request.get("/api/meta");
  expect(metadata.ok()).toBe(true);
  const meta: components["schemas"]["MetaResponse"] = await metadata.json();
  const real = meta.engine === "real";
  if (project.name === "real-tour") expect(real).toBe(true);

  await page.goto("/");
  const tour = page.getByRole("complementary", { name: "Guided tour" });
  const next = tour.getByRole("button", { name: "Next" });
  const step = async (position: number) => {
    await expect(
      tour.getByText(new RegExp(`Step ${position} of 6`)),
    ).toBeVisible();
    await expect(page).toHaveTitle(/Second Thought/);
    expect(new URL(page.url()).searchParams.get("tour")).toBe(String(position));
  };
  const reset = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === "/api/session/reset" &&
      response.request().method() === "POST" &&
      response.ok(),
  );
  await page.getByRole("button", { name: "Start the 2-minute tour" }).click();
  await reset;

  await step(1);
  const thought = page.getByRole("region", {
    name: "Second Thought",
    exact: true,
  });
  const reliance = thought.getByRole("region", { name: "Reliance receipt" });
  await expect(reliance.getByTestId("gate-decision-line")).toHaveText(/^ASK/);
  await expect(
    thought.getByRole("listitem").filter({ hasText: "D-1042" }),
  ).toContainText("PAUSED");
  await reliance.getByRole("link", { name: "Why?" }).click();
  await expect(page.getByText("4 STALE beliefs")).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Stale beliefs" }).getByRole("listitem"),
  ).toHaveCount(4);
  await expect(
    page.getByRole("button", { name: "Blast radius" }),
  ).toHaveAttribute("aria-pressed", "true");
  if (real) {
    await page.getByText("Highlighted nodes", { exact: true }).click();
    const highlighted = page.getByRole("list", {
      name: "Highlighted graph nodes",
    });
    for (const name of [
      "Delivery address",
      "Nearest branch",
      "Timezone",
      "Currency",
    ]) {
      await expect(
        highlighted.getByText(new RegExp(`^${name} · .* · STALE$`, "i")),
      ).toBeVisible();
    }
    await expect(highlighted.getByText(/^E11 · /)).toBeVisible();
    await expect(
      highlighted.getByText(/^D-1042 · .* · Paused$/i),
    ).toBeVisible();
    await page.getByText("Highlighted nodes", { exact: true }).click();
  }
  await step(1);

  await next.click();
  await step(2);
  await page.reload();
  await step(2);
  await expect(reliance.getByTestId("gate-decision-line")).toHaveText(
    /^VERIFY/,
  );
  await expect(
    reliance.getByText("5 mentions · 1 independent root"),
  ).toBeVisible();
  const loyalty = thought.getByRole("region", {
    name: "Current loyalty evidence",
  });
  await loyalty
    .getByRole("button", { name: "Verify with loyalty system" })
    .click();
  await expect(
    loyalty.getByRole("heading", { name: "Loyalty tier Silver" }).locator(".."),
  ).toContainText("KNOWN");
  await expect(
    loyalty.getByRole("heading", { name: "Loyalty tier Gold" }).locator(".."),
  ).toContainText("SUPERSEDED");

  await next.click();
  await step(3);
  await expect(
    thought.getByRole("heading", { name: "Blast radius" }),
  ).toBeVisible();
  await tour
    .getByRole("button", { name: "Confirm forgetting and open receipt" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Forget receipt" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Verify signature" }).click();
  await expect(page.getByText("VALID", { exact: true })).toBeVisible();
  const completedForget = new URL(page.url()).pathname;
  const table = page.getByRole("table", { name: "Leak-probe results" });
  await expect(table.getByRole("row")).toHaveCount(14);
  await expect(
    table.getByRole("columnheader", { name: /Second Thought.*0\/12 leaked/ }),
  ).toBeVisible();
  await expect(
    table.getByRole("columnheader", { name: /^Positive control/ }),
  ).toContainText(`${real ? 9 : 12}/12 leaked`);
  await expect(
    table.getByRole("row", { name: /Storage byte scan/ }),
  ).toContainText("0 hits");

  await next.click();
  await step(4);
  await expect(
    page.getByRole("heading", { name: "What do you remember about me?" }),
  ).toBeVisible();
  await page
    .getByRole("article", { name: "Delivery address", exact: true })
    .getByRole("button", { name: /^Restrict/ })
    .click();
  await expect(
    page.getByRole("group", { name: "Purpose restrictions" }),
  ).toBeVisible();

  await page.reload();
  await step(4);
  if (real) {
    const refreshed: components["schemas"]["MetaResponse"] = await (
      await page.request.get("/api/meta")
    ).json();
    expect(refreshed.suggestions?.some(({ id }) => id === "T3")).toBe(false);
  }
  await tour.getByRole("button", { name: "Back" }).click();
  await step(3);
  expect(new URL(page.url()).pathname).toBe(completedForget);
  await expect(
    page.getByRole("heading", { name: "Forget receipt" }),
  ).toBeVisible();
  await next.click();
  await step(4);

  await next.click();
  await step(5);
  const timeline = page.getByRole("region", { name: "Ledger timeline" });
  const historical = page.getByRole("region", { name: "Historical belief" });
  await expect(timeline.getByRole("slider")).toHaveAttribute(
    "aria-valuetext",
    /Nov 20/,
  );
  await expect(
    historical.getByText("Riyadh", { exact: true }).first(),
  ).toBeVisible();
  await expect(historical.getByText("KNOWN", { exact: true })).toBeVisible();
  await expect(page.getByText("0 STALE beliefs")).toBeVisible();
  await tour.getByRole("button", { name: "Go to Nov 22" }).click();
  await expect(timeline.getByRole("slider")).toHaveAttribute(
    "aria-valuetext",
    /Nov 22/,
  );
  await expect(page.getByText("4 STALE beliefs")).toBeVisible();

  await next.click();
  await step(6);
  await expect(page.getByRole("heading", { name: "Evaluation" })).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Where it breaks" }),
  ).toBeVisible();
  await tour.getByRole("button", { name: "Back" }).click();
  await step(5);
  await tour.getByRole("button", { name: "Exit" }).click();
  await expect(tour).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Justification graph" }),
  ).toBeVisible();
});

test("an erased synthetic loyalty tier cannot return from a saved tour URL after reload", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const response = await page.request.get("/api/meta");
  expect(response.ok()).toBe(true);
  const meta: components["schemas"]["MetaResponse"] = await response.json();
  test.skip(meta.engine !== "real", "requires server-side receipt erasure");
  const refund = meta.suggestions?.find(({ id }) => id === "T2");
  if (!refund) throw new Error("Missing the refund demo");

  await page.goto("/?tour=2");
  const tour = page.getByRole("complementary", { name: "Guided tour" });
  const reliance = page.getByRole("region", { name: "Reliance receipt" });
  await expect(
    reliance.getByRole("heading", { name: "Loyalty tier Gold", exact: true }),
  ).toBeVisible();
  const url = page.url();
  const storage = () =>
    page.evaluate(() => JSON.stringify({ ...sessionStorage }));
  expect(await storage()).not.toMatch(/\bgold\b/i);
  expect(await storage()).not.toContain(refund.text);

  await tour.getByRole("button", { name: "Exit" }).click();
  expect(
    (
      await page.request.post(`/api/subjects/${refund.subject}/forget`, {
        data: { kind: "fact", target: "loyalty_tier" },
      })
    ).ok(),
  ).toBe(true);
  await page.reload();
  await page.goto(url);

  await expect(tour.getByRole("alert")).toHaveText(
    "The saved demo turn is unavailable.",
  );
  await expect(reliance).toHaveCount(0);
  await expect(page.getByRole("main")).not.toContainText(/\bgold\b/i);
  expect(await storage()).not.toMatch(/\bgold\b/i);
});
