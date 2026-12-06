import { expect, test } from "@playwright/test";
import { parseTimeline } from "@/features/tour/timeline";

test.use({ viewport: { width: 1280, height: 720 } });

test("presents the six demo steps hands-free and finishes within the draft timeline plus five seconds", async ({
  page,
}) => {
  const response = await page.request.get("/video/timeline.json");
  expect(response.ok()).toBe(true);
  const segments = parseTimeline(await response.json());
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
  await expect(page.getByText("4 STALE beliefs")).toBeVisible({
    timeout: 25_000,
  });

  await atStep(2);
  const loyalty = page.getByRole("region", {
    name: "Current loyalty evidence",
  });
  await expect(
    loyalty.getByText("5 mentions · 1 independent root"),
  ).toBeVisible();
  await expect(loyalty.getByText("Silver", { exact: true })).toBeVisible({
    timeout: 20_000,
  });

  await atStep(3);
  await expect(page.getByText("VALID", { exact: true })).toBeVisible({
    timeout: 12_000,
  });
  await expect(
    page.getByRole("table", { name: "Leak-probe results" }),
  ).toBeInViewport();

  await atStep(4);
  await expect(
    page.getByRole("group", { name: "Purpose restrictions" }),
  ).toBeVisible();
  await atStep(5);
  await expect(page.getByText("0 STALE beliefs")).toBeVisible();
  await expect(page.getByText("4 STALE beliefs")).toBeVisible({
    timeout: 8_000,
  });
  await atStep(6);
  await expect(page.getByRole("heading", { name: "Evaluation" })).toBeVisible();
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
