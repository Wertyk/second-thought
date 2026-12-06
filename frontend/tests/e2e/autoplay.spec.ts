import { parseTimeline } from "@/features/tour/timeline";
import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

test.use({ viewport: { width: 1280, height: 720 } });

test("presents the six demo steps hands-free and finishes within the timeline plus five seconds", async ({
  page,
}, { project }) => {
  const metadata = await page.request.get("/api/meta");
  expect(metadata.ok()).toBe(true);
  const meta: components["schemas"]["MetaResponse"] = await metadata.json();
  const real = meta.engine === "real";
  if (project.name === "real-autoplay") expect(real).toBe(true);

  const response = await page.request.get("/video/timeline.json");
  expect(response.ok()).toBe(true);
  expect(response.headers()["content-type"]).toMatch(/^application\/json\b/);
  const segments = parseTimeline(await response.json());
  expect([...new Set(segments.map(({ step }) => step))]).toEqual([
    1, 2, 3, 4, 5, 6,
  ]);
  const last = segments.at(-1);
  if (!last) throw new Error("Missing the final presenter segment");
  const duration = last.start_ms + last.duration_ms;
  test.setTimeout(duration + 20_000);

  await page.goto("/?autoplay=1");
  const captions = page.getByRole("complementary", {
    name: "Presenter captions",
  });
  const search = (key: string) => new URL(page.url()).searchParams.get(key);
  const atStep = (step: number, timeout = 25_000) =>
    expect.poll(() => search("tour"), { timeout }).toBe(String(step));

  await atStep(1, 10_000);
  const started = Number(search("tourStarted"));
  expect(started).toBeGreaterThan(0);
  await expect(captions).toContainText(segments[0]?.caption ?? "");
  await expect(captions).toBeInViewport({ ratio: 1 });
  await expect(
    page.getByRole("complementary", { name: "Guided tour" }),
  ).toHaveCount(0);
  const thought = page.getByRole("region", {
    name: "Second Thought",
    exact: true,
  });
  const reliance = thought.getByRole("region", { name: "Reliance receipt" });
  await expect(reliance.getByTestId("gate-decision-line")).toHaveText(/^ASK/);
  await expect(
    thought.getByRole("listitem").filter({ hasText: "D-1042" }),
  ).toContainText("PAUSED");
  await expect(page.getByText("4 STALE beliefs")).toBeVisible({
    timeout: 25_000,
  });

  await atStep(2);
  await expect(reliance.getByTestId("gate-decision-line")).toHaveText(
    /^VERIFY/,
  );
  await expect(
    thought
      .getByRole("listitem")
      .filter({ hasText: /refund instant no photo/i }),
  ).toContainText("HELD");
  const loyalty = thought.getByRole("region", {
    name: "Current loyalty evidence",
  });
  const gold = loyalty
    .getByRole("heading", { name: /^Loyalty tier\s*Gold$/ })
    .locator("..");
  await expect(gold).toContainText("UNSURE");
  await expect(loyalty.getByTestId("projected-probability")).toHaveText(
    real ? "43%" : "41%",
  );
  await expect(
    loyalty.getByText("5 mentions · 1 independent root"),
  ).toBeVisible();
  const verification = await page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === "/api/verify/lookup_loyalty" &&
      response.request().method() === "POST",
    { timeout: 20_000 },
  );
  expect(verification.ok()).toBe(true);
  expect(await verification.json()).toMatchObject({
    status: "verified",
    record: { value: expect.stringMatching(/^silver$/i) },
  });
  await expect(
    loyalty
      .getByRole("heading", { name: /^Loyalty tier\s*Silver$/ })
      .locator(".."),
  ).toContainText("KNOWN");
  await expect(gold).toContainText("SUPERSEDED");

  await atStep(3);
  await expect(
    thought.getByRole("heading", { name: "Blast radius" }),
  ).toBeVisible();
  await expect(page.getByText("VALID", { exact: true })).toBeVisible({
    timeout: 12_000,
  });
  const probes = page.getByRole("table", { name: "Leak-probe results" });
  await expect(probes).toBeInViewport();
  await expect(probes.getByRole("row")).toHaveCount(14);
  await expect(
    probes.getByRole("columnheader", { name: /Second Thought.*0\/12 leaked/ }),
  ).toBeVisible();
  await expect(
    probes.getByRole("columnheader", { name: /^Positive control/ }),
  ).toContainText(`${real ? 8 : 12}/12 leaked`);
  await expect(
    probes.getByRole("row", { name: /Storage byte scan/ }),
  ).toContainText("0 hits");

  await atStep(4);
  const address = page.getByRole("article", {
    name: "Delivery address",
    exact: true,
  });
  await expect(
    address.getByRole("group", { name: "Purpose restrictions" }),
  ).toBeVisible();
  await atStep(5);
  const slider = page
    .getByRole("region", { name: "Ledger timeline" })
    .getByRole("slider");
  await expect(slider).toHaveAttribute("aria-valuetext", /Nov 20/);
  await expect(page.getByText("0 STALE beliefs")).toBeVisible();
  const historical = page.getByRole("region", { name: "Historical belief" });
  await expect(
    historical.getByText("Riyadh", { exact: true }).first(),
  ).toBeVisible();
  await expect(historical.getByText("KNOWN", { exact: true })).toBeVisible();
  await expect(slider).toHaveAttribute("aria-valuetext", /Nov 22/, {
    timeout: 8_000,
  });
  await expect(page.getByText("4 STALE beliefs")).toBeVisible({
    timeout: 8_000,
  });
  await atStep(6);
  await expect(page.getByRole("heading", { name: "Evaluation" })).toBeVisible();
  await expect(
    page.getByRole("table", { name: "Development metrics" }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Where it breaks" }),
  ).toBeVisible();
  await expect(page).toHaveTitle(/Second Thought/);
  await expect(captions).toContainText(last.caption, { timeout: 12_000 });

  await expect(captions).toHaveCount(0, {
    timeout: Math.max(1000, started + duration + 5_000 - Date.now()),
  });
  expect(Date.now() - started).toBeLessThanOrEqual(duration + 5_000);
  expect(search("autoplay")).toBeNull();
  expect(search("tour")).toBeNull();
  await expect(page.getByRole("heading", { name: "Evaluation" })).toBeVisible();
});

test("holds the outcome caption while the forget receipt is delayed", async ({
  page,
}) => {
  const timeline = await page.request.get("/video/timeline.json");
  expect(timeline.ok()).toBe(true);
  const original = parseTimeline(await timeline.json());
  const verdictIndex = original.findLastIndex(({ step }) => step === 3);
  let start = 0;
  const segments = original.map((segment, index) => {
    const duration = index === verdictIndex ? 30_000 : 100;
    const updated = { ...segment, start_ms: start, duration_ms: duration };
    start += duration;
    return updated;
  });
  await page.route("**/video/timeline.json", (route) =>
    route.fulfill({ json: { segments } }),
  );
  let release = () => {};
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/subjects/*/forget", async (route) => {
    await wait;
    await route.continue();
  });
  try {
    const requested = page.waitForRequest((request) =>
      new URL(request.url()).pathname.endsWith("/forget"),
    );
    await page.goto("/?autoplay=1");
    await requested;
    const captions = page.getByRole("complementary", {
      name: "Presenter captions",
    });
    const probe = segments[verdictIndex];
    if (!probe) throw new Error("Missing the probe caption");
    await expect
      .poll(() => {
        const started = Number(
          new URL(page.url()).searchParams.get("tourStarted"),
        );
        return Date.now() >= started + probe.start_ms;
      })
      .toBe(true);
    await expect(captions).toHaveText("Preparing the forget receipt…");
    await expect(
      page.getByRole("heading", { name: "Forget receipt" }),
    ).toHaveCount(0);
    release();
    await expect(
      page.getByRole("heading", { name: "Forget receipt" }),
    ).toBeVisible({
      timeout: 15_000,
    });
    await expect(captions).toHaveText(probe.caption, { timeout: 15_000 });
  } finally {
    release();
  }
});
