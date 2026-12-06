import { expect, test } from "./support/test";

test("reset restores the demo clock and a new tour starts at step one", async ({
  page,
}) => {
  await page.goto("/");
  const reset = page.getByRole("button", { name: "Reset demo" });
  await expect(reset).toBeEnabled();

  const start = page.getByRole("button", { name: "Start the 2-minute tour" });
  const waitForReset = () =>
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/session/reset" &&
        response.request().method() === "POST",
    );
  const [initialReset] = await Promise.all([waitForReset(), start.click()]);
  expect(initialReset.ok()).toBe(true);
  const { now } = await initialReset.json();
  await expect(page).toHaveURL(/[?&]tour=1(?:&|$)/);
  const previousRun = new URL(page.url()).searchParams.get("tourRun");
  expect(previousRun).toBeTruthy();
  const tour = page.getByRole("complementary", { name: "Guided tour" });
  const cascade = tour.getByRole("button", { name: "Show the cascade" });
  const next = tour.getByRole("button", { name: "Next" });
  await expect(cascade).toBeEnabled();
  await cascade.click();
  await expect(next).toBeEnabled();
  await next.click();
  await expect(page).toHaveURL(/[?&]tour=2(?:&|$)/);
  await page.getByRole("link", { name: "Second Thought", exact: true }).click();
  await expect(reset).toBeEnabled();
  await expect(page).toHaveURL(/[?&]tour=2(?:&|$)/);

  const advance = await page.request.post("/api/clock", {
    data: { advance_seconds: 3600 },
  });
  expect(advance.ok()).toBe(true);
  expect((await advance.json()).now).not.toBe(now);

  const [resetResponse] = await Promise.all([waitForReset(), reset.click()]);
  expect(resetResponse.ok()).toBe(true);
  expect((await resetResponse.json()).now).toBe(now);
  await expect(page).not.toHaveURL(/[?&]tour=/);

  await start.click();
  await expect(page).toHaveURL(/[?&]tour=1(?:&|$)/);
  expect(new URL(page.url()).searchParams.get("tourRun")).not.toBe(previousRun);
});

test("shows the recorded-response banner when the live model is paused", async ({
  page,
}, { project }) => {
  test.skip(
    project.metadata.engine !== "fake",
    "isolates banner rendering with a fixed UI fixture",
  );
  await page.route("**/api/meta", async (route) => {
    const response = await route.fetch();
    const meta = await response.json();
    await route.fulfill({
      response,
      json: { ...meta, llm_mode: "replay", live_model_paused: true },
    });
  });
  await page.goto("/");
  await expect(
    page.getByText("Live model paused — showing recorded responses"),
  ).toBeVisible();
});

test("labels synthetic data on direct visits and across navigation in fake mode", async ({
  page,
}) => {
  const response = await page.request.get("/api/meta");
  expect(response.ok()).toBe(true);
  test.skip(
    (await response.json()).engine !== "fake",
    "The development fake engine is not active.",
  );

  await page.goto("/about");
  const label = page.getByRole("status").filter({ hasText: "Synthetic data" });
  await expect(label).toBeVisible();
  await page.getByRole("link", { name: "Calibration" }).click();
  await expect(label).toBeVisible();
});

test("starts a visibly new demo when the browser returns with an ended session", async ({
  page,
  context,
}) => {
  const response = await page.request.get("/api/meta");
  expect(response.ok()).toBe(true);
  test.skip(
    (await response.json()).engine !== "real",
    "This demo has no visitor sandboxes.",
  );

  const original = (await context.cookies()).find(
    ({ name }) => name === "st_sid",
  );
  if (!original) throw new Error("Missing the visitor cookie");
  const [id, , signature] = original.value.split(".");
  // The browser presents an obsolete cookie on a fresh page request.
  await context.addCookies([{ ...original, value: `${id}.1.${signature}` }]);

  const refused = await page.request.get("/api/meta");
  expect(refused.status()).toBe(409);
  await page.goto("/");
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Your previous demo session ended" }),
  ).toContainText("original sample data");
  await expect(
    page.getByRole("button", { name: "Start the 2-minute tour" }),
  ).toBeEnabled();
  const renewed = (await context.cookies()).find(
    ({ name }) => name === "st_sid",
  );
  expect(renewed?.value.split(".")[0]).toBeTruthy();
  expect(renewed?.value.split(".")[0]).not.toBe(id);
});

test("pauses the real live fallback when the model budget is exhausted", async ({
  page,
}, { project }) => {
  test.skip(
    !project.metadata.paused,
    "requires a real server with a live fallback and zero budget",
  );
  const [response] = await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/meta" && response.ok(),
    ),
    page.goto("/"),
  ]);
  expect(await response.json()).toMatchObject({
    engine: "real",
    llm_mode: "replay",
    live_model_paused: true,
    replay_miss: "offline",
    daily_budget_remaining_usd: 0,
  });
  await expect(
    page.getByText("Live model paused — showing recorded responses"),
  ).toBeVisible();
  await expect(
    page.getByText("Replay misses use deterministic rules."),
  ).toBeVisible();
});
