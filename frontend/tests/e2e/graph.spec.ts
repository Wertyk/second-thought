import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

type Schema = components["schemas"];

test("scrubs the Nov 20 and Nov 22 cascade with provenance at 1280 × 720", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  const meta: Schema["MetaResponse"] = await (
    await page.request.get("/api/meta")
  ).json();
  if (process.env.E2E_ENGINE === "real") expect(meta.engine).toBe("real");
  const subject = meta.suggestions?.find(({ id }) => id === "T1")?.subject;
  if (!subject) throw new Error("Missing the cascade demo subject");

  await page.goto(`/graph/${subject}`);
  await expect(page).toHaveTitle(/Second Thought/);
  if (meta.engine === "fake") {
    await expect(
      page.getByRole("status").filter({ hasText: "Synthetic data" }),
    ).toBeVisible();
  }
  const graph = page.getByRole("region", {
    name: "Justification graph canvas",
  });
  const timeline = page.getByRole("region", { name: "Ledger timeline" });
  const details = page.getByRole("complementary", {
    name: "Node details and as-of inspector",
  });
  const nodeLayer = graph.locator('canvas[data-id$="-node"]');
  const expectDrawnGraph = async () => {
    await expect(nodeLayer).toBeVisible();
    await expect
      .poll(() =>
        nodeLayer.evaluate((canvas) => {
          if (
            !(canvas instanceof HTMLCanvasElement) ||
            !canvas.width ||
            !canvas.height
          )
            return false;
          const pixels = canvas
            .getContext("2d")
            ?.getImageData(0, 0, canvas.width, canvas.height).data;
          return (
            pixels?.some((value, index) => index % 4 === 3 && value > 0) ??
            false
          );
        }),
      )
      .toBe(true);
  };
  await expectDrawnGraph();
  for (const panel of [graph, timeline, details]) {
    await expect(panel).toBeInViewport({ ratio: 1 });
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    1280,
  );

  const heading = page.getByRole("heading", { name: "Justification graph" });
  const back = page.getByRole("link", { name: "Back to chat" });
  const timelineBand = await timeline.boundingBox();
  if (!timelineBand) throw new Error("Missing timeline band");
  for (const element of [heading, back]) {
    const bounds = await element.boundingBox();
    if (!bounds) throw new Error("Missing graph header content");
    expect(bounds.y).toBeGreaterThanOrEqual(timelineBand.y);
    expect(bounds.y + bounds.height).toBeLessThanOrEqual(
      timelineBand.y + timelineBand.height,
    );
  }
  expect(
    await page.evaluate(() => document.documentElement.scrollHeight),
  ).toBeLessThanOrEqual(720);
  expect(
    await details.evaluate((element) => getComputedStyle(element).overflowY),
  ).toBe("auto");

  const originalHeight = Number(await nodeLayer.getAttribute("height"));
  await graph.getByRole("button", { name: "Fit graph" }).click();
  await page.setViewportSize({ width: 1280, height: 800 });
  await expect
    .poll(async () => Number(await nodeLayer.getAttribute("height")))
    .toBeGreaterThan(originalHeight);
  await expectDrawnGraph();
  await page.setViewportSize({ width: 1280, height: 720 });
  await expect(nodeLayer).toHaveAttribute("height", String(originalHeight));
  await graph.getByRole("button", { name: "Reset zoom" }).click();

  const asOf = page.getByRole("button", { name: "As-of inspector" });
  await asOf.click();
  const attribute = page.getByRole("combobox", {
    name: "Belief at selected time",
  });
  await attribute.selectOption("home_city");
  const dateInput = page.getByLabel("As-of date");
  const historical = page.getByRole("region", { name: "Historical belief" });
  const chooseDate = async (date: string) => {
    const responses = ["graph", "asof"].map((endpoint) =>
      page.waitForResponse((response) => {
        const url = new URL(response.url());
        const instant = Date.parse(`${date}T09:00:00+03:00`);
        return (
          response.ok() &&
          url.pathname === `/api/subjects/${subject}/${endpoint}` &&
          Date.parse(url.searchParams.get("valid_at") ?? "") === instant &&
          Date.parse(url.searchParams.get("tx_at") ?? "") === instant &&
          (endpoint !== "asof" ||
            url.searchParams.get("attribute") === "home_city")
        );
      }),
    );
    const [snapshot] = await Promise.all([...responses, dateInput.fill(date)]);
    if (!snapshot) throw new Error("Missing the historical graph response");
    const payload: Schema["GraphResponse"] = await snapshot.json();
    return payload.nodes
      .filter(({ data }) => data.state === "STALE")
      .map(({ data }) => data.attribute)
      .sort();
  };

  expect(await chooseDate("2026-11-20")).toEqual([]);
  await expect(details.getByText("0 STALE beliefs")).toBeVisible();
  await expect(
    historical.getByText("Riyadh", { exact: true }).first(),
  ).toBeVisible();
  await expect(historical.getByText("KNOWN", { exact: true })).toBeVisible();

  const slider = timeline.getByRole("slider");
  await slider.press("ArrowRight");
  await expect(slider).toHaveAttribute("aria-valuetext", /E11 · Nov 21/);
  await expect(details.getByText("4 STALE beliefs")).toBeVisible();

  expect(await chooseDate("2026-11-22")).toEqual([
    "currency",
    "delivery_address",
    "nearest_branch",
    "timezone",
  ]);
  await expect(
    historical.getByText("CONTESTED", { exact: true }).first(),
  ).toBeVisible();
  const stale = details.getByRole("list", { name: "Stale beliefs" });
  await expect(stale.getByRole("button")).toHaveText([
    "Currency",
    "Delivery address",
    "Nearest branch",
    "Timezone",
  ]);
  await expectDrawnGraph();

  await asOf.click();
  const picker = page.getByRole("combobox", { name: "Select graph node" });
  await picker.selectOption("E11");
  await expect(details.getByRole("heading", { name: "Voice" })).toBeVisible();
  await expect(details.getByText("Valid time", { exact: true })).toBeVisible();
  await expect(
    details.getByText("Recorded time", { exact: true }),
  ).toBeVisible();
  if (meta.engine === "real") {
    await expect(
      details.getByRole("list", { name: "Claim roots" }),
    ).toContainText("Self");
    await picker.selectOption({ label: "Home city · Dubai" });
    await expect(
      details.getByText("Dec 1, 00:00", { exact: true }),
    ).toBeVisible();
    await picker.selectOption("E11");
  } else {
    await picker.selectOption({ label: "Home city · Riyadh · CONTESTED" });
  }

  const blast = page.getByRole("button", { name: "Blast radius" });
  await blast.click();
  await expect(blast).toHaveAttribute("aria-pressed", "true");
  await expect(
    graph.getByText(meta.engine === "real" ? "7 downstream" : "5 downstream"),
  ).toBeVisible();
  await stale.getByRole("button", { name: "Delivery address" }).click();
  const address = details.getByRole("region", {
    name: "Delivery address",
    exact: true,
  });
  await expect(
    address.getByRole("heading", { name: "Delivery address", exact: true }),
  ).toBeVisible();
  await expect(address.getByTestId("opinion-bar")).toBeVisible();
  await expect(address.getByTestId("projected-probability")).toBeVisible();
});
