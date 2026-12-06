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
}) => {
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
