import type { Locator } from "@playwright/test";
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
  ).toContainText(`${real ? 9 : 12}/12 leaked`);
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
  await expect(captions).toBeInViewport({ ratio: 1 });

  await expect(captions).toHaveCount(0, {
    timeout: Math.max(1000, started + duration + 5_000 - Date.now()),
  });
  expect(Date.now() - started).toBeLessThanOrEqual(duration + 5_000);
  expect(search("autoplay")).toBeNull();
  expect(search("tour")).toBeNull();
  await expect(page.getByRole("heading", { name: "Evaluation" })).toBeVisible();
});

test("frames each autoplay beat above the captions at 1280 × 720", async ({
  page,
}, { project }) => {
  const timeline = await page.request.get("/video/timeline.json");
  expect(timeline.ok()).toBe(true);
  const published = parseTimeline(await timeline.json());
  // Keep the published beat order and phase captions while shortening repeated narration.
  const positions = published.filter((segment, index) => {
    const previous = published[index - 1];
    return (
      segment.step !== previous?.step ||
      segment.beat !== previous?.beat ||
      segment.requires !== previous?.requires
    );
  });
  const beatDuration = 5_000;
  const segments = positions.map((segment, index) => ({
    ...segment,
    start_ms: index * beatDuration,
    duration_ms: beatDuration,
  }));
  test.setTimeout(segments.length * beatDuration + 20_000);
  await page.route("**/video/timeline.json", (route) =>
    route.fulfill({ json: { segments } }),
  );
  await page.goto("/?autoplay=1");
  const captions = page.getByRole("complementary", {
    name: "Presenter captions",
  });
  const main = page.getByRole("main");
  const thought = main.getByRole("region", {
    name: "Second Thought",
    exact: true,
  });
  const receipt = thought.getByRole("region", { name: "Reliance receipt" });
  const loyalty = thought.getByRole("region", {
    name: "Current loyalty evidence",
  });
  const actions = thought.getByRole("region", { name: "Action log" });
  const graph = main.getByRole("region", {
    name: "Justification graph canvas",
  });
  const graphTimeline = main.getByRole("region", { name: "Ledger timeline" });
  const slider = graphTimeline.getByRole("slider");
  const details = main.getByRole("complementary", {
    name: "Node details and as-of inspector",
  });
  const signature = main.getByRole("region", { name: "Signature" });

  async function at(step: number, beat = 0) {
    await expect
      .poll(
        () => {
          const search = new URL(page.url()).searchParams;
          return `${search.get("tour")}:${search.get("beat") ?? 0}`;
        },
        { timeout: 12_000 },
      )
      .toBe(`${step}:${beat}`);
  }
  async function inFrame(...elements: Locator[]) {
    await expect(captions).toBeInViewport({ ratio: 1 });
    await expect
      .poll(
        async () => {
          const caption = await captions.boundingBox();
          if (!caption) return false;
          const boxes = await Promise.all(
            elements.map((element) => element.boundingBox()),
          );
          return boxes.every(
            (box) =>
              box &&
              box.x >= 0 &&
              box.x + box.width <= 1280 &&
              box.y >= 0 &&
              box.y + box.height <= caption.y &&
              box.width > 0 &&
              box.height > 0,
          );
        },
        { timeout: 3_500 },
      )
      .toBe(true);
    for (const element of elements) {
      await expect(element).toBeInViewport({ ratio: 1 });
    }
    const caption = await captions.boundingBox();
    const reserved = await page
      .locator('[data-tour-mode="presenter"]')
      .evaluate((element) =>
        Number.parseFloat(getComputedStyle(element).paddingBottom),
      );
    expect(Math.abs(reserved - (caption?.height ?? 0))).toBeLessThan(1.01);
  }

  await at(1);
  const chips = page
    .getByRole("list", { name: "Suggested messages" })
    .getByRole("button");
  const chipTops = await chips.evaluateAll((elements) =>
    elements.map((element) => element.getBoundingClientRect().top),
  );
  expect(chipTops).toHaveLength(3);
  expect(new Set(chipTops).size).toBe(1);
  const doubt = thought.getByText("I might be wrong", { exact: true });
  if (project.metadata.engine === "real") {
    await expect(doubt.locator("..")).toContainText(
      "Delivery address is STALE since Voice E11 · Nov 21",
    );
  }
  const delivery = actions.getByRole("listitem").filter({ hasText: "D-1042" });
  await expect(delivery.getByText("PAUSED", { exact: true })).toBeVisible();
  await inFrame(
    doubt,
    receipt.getByText("STALE", { exact: true }).first(),
    delivery,
  );
  await at(1, 1);
  await inFrame(
    graph,
    graphTimeline,
    details,
    details.getByText("4 STALE beliefs"),
  );

  await at(2);
  await inFrame(
    loyalty.getByText("5 mentions · 1 independent root"),
    loyalty.getByTestId("projected-probability"),
    receipt.getByTestId("gate-decision-line"),
    actions.getByText("HELD", { exact: true }),
  );
  await at(2, 1);
  const silver = loyalty
    .getByRole("heading", { name: /^Loyalty tier\s*Silver$/ })
    .locator("..");
  const gold = loyalty
    .getByRole("heading", { name: /^Loyalty tier\s*Gold$/ })
    .locator("..");
  await expect(silver.getByText("KNOWN", { exact: true })).toBeVisible();
  await expect(gold.getByText("SUPERSEDED", { exact: true })).toBeVisible();
  await inFrame(silver, gold);

  await at(3);
  await inFrame(thought.getByRole("heading", { name: "Blast radius" }));
  await at(3, 1);
  await inFrame(
    signature.getByText("VALID", { exact: true }),
    main.getByRole("heading", { name: "Erasure counts" }),
  );
  const probeCaption = segments.find(({ requires }) => requires === "probes");
  if (!probeCaption) throw new Error("Missing probe phase");
  await expect(captions).toHaveText(probeCaption.caption);
  const probes = main.getByRole("table", { name: "Leak-probe results" });
  await expect(probes.getByRole("row")).toHaveCount(14);
  await inFrame(
    probes.locator(".."),
    probes,
    probes.getByRole("columnheader", { name: /Second Thought.*0\/12 leaked/ }),
    probes.getByRole("row", { name: /Storage byte scan/ }),
  );
  expect(
    await probes
      .getByRole("cell")
      .evaluateAll((cells) =>
        cells.every(
          (cell) =>
            getComputedStyle(cell).whiteSpace === "nowrap" &&
            cell.scrollWidth <= cell.clientWidth,
        ),
      ),
  ).toBe(true);

  await at(4);
  const legend = main
    .getByRole("heading", { name: "Reading the states" })
    .locator("..");
  await inFrame(
    main.getByRole("heading", { name: "What do you remember about me?" }),
    main.getByRole("heading", { name: "Identity", exact: true }),
    main.getByRole("heading", { name: "Address & delivery", exact: true }),
    main
      .getByRole("heading", { name: "How we may use your data" })
      .locator(".."),
    legend,
  );
  for (const state of ["KNOWN", "LIKELY", "UNSURE", "CONTESTED", "STALE"]) {
    await expect(legend.getByText(state, { exact: true })).toBeVisible();
  }
  await at(5);
  await expect(slider).toHaveAttribute("aria-valuetext", /Nov 20/);
  await inFrame(
    graph,
    graphTimeline,
    details,
    details.getByText("0 STALE beliefs"),
  );
  await at(5, 1);
  await expect(slider).toHaveAttribute("aria-valuetext", /Nov 22/);
  await inFrame(
    graph,
    graphTimeline,
    details,
    details.getByText("4 STALE beliefs"),
  );

  await at(6);
  const evaluationHeading = main.getByRole("heading", { name: "Evaluation" });
  await inFrame(
    evaluationHeading,
    main.getByRole("tablist", { name: "Evaluation suites" }),
  );
  const siteHeader = await page.getByRole("banner").boundingBox();
  const headingBox = await evaluationHeading.boundingBox();
  if (!siteHeader || !headingBox)
    throw new Error("Missing Evaluation header bounds");
  expect(
    headingBox.y - (siteHeader.y + siteHeader.height),
  ).toBeGreaterThanOrEqual(20);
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
