import { expect, test } from "@playwright/test";
import type { components } from "@/shared/api/schema";

type Schema = components["schemas"];

test("compares both agents, follows Why, and refreshes the ledger after echo and verification", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  expect((await page.request.post("/api/session/reset")).ok()).toBe(true);
  const meta: Schema["MetaResponse"] = await (
    await page.request.get("/api/meta")
  ).json();
  const suggestions = meta.suggestions ?? [];
  const delivery = suggestions.find(({ id }) => id === "T1");
  const refund = suggestions.find(({ id }) => id === "T2");
  if (!delivery || !refund)
    throw new Error("Missing the delivery and refund demo turns");
  const subject = delivery.subject;
  const actionsPath = `/api/subjects/${subject}/actions`;
  const loyaltyPath = `/api/subjects/${subject}/beliefs/loyalty_tier`;
  const responseFrom = (path: string, method: "GET" | "POST") =>
    page.waitForResponse((response) => {
      const { pathname, search } = new URL(response.url());
      return (
        pathname + search === path &&
        response.request().method() === method &&
        response.ok()
      );
    });
  const actionResponses = () =>
    ["baseline", "second_thought"].map((agent) =>
      responseFrom(`${actionsPath}?agent=${agent}`, "GET"),
    );

  await page.goto(`/c/${subject}`);
  await expect(page).toHaveTitle(/Second Thought/);
  const composer = page.getByRole("textbox", { name: "Message both agents" });
  await expect(composer).toHaveCount(1);
  await composer.focus();
  await expect(composer).toBeFocused();
  await expect(
    page.getByRole("list", { name: "Suggested messages" }).getByRole("button"),
  ).toHaveText(
    suggestions
      .filter((row) => row.subject === subject)
      .map(({ text }) => text),
  );

  const [deliveryResponse] = await Promise.all([
    responseFrom("/api/chat/turn", "POST"),
    ...actionResponses(),
    page.getByRole("button", { name: delivery.text, exact: true }).click(),
  ]);
  expect(deliveryResponse.request().postDataJSON()).toMatchObject({
    subject,
    text: delivery.text,
    channel: delivery.channel,
    agents: ["baseline", "second_thought"],
  });
  expect(deliveryResponse.request().postDataJSON()).not.toHaveProperty(
    "purpose",
  );
  const baseline = page.getByRole("region", { name: "Typical agent memory" });
  const secondThought = page.getByRole("region", {
    name: "Second Thought",
    exact: true,
  });
  const baselineLog = baseline.getByRole("region", { name: "Action log" });
  const baselineDelivery = baselineLog
    .getByRole("listitem")
    .filter({ hasText: "Delivery recurring friday" });
  await expect(baselineDelivery.getByText("ACTIVE")).toBeVisible();
  await expect(
    baselineDelivery.getByText(/confirmed for Friday.*Riyadh/),
  ).toBeVisible();
  const receipt = secondThought.getByRole("region", {
    name: "Reliance receipt",
  });
  const deliveryRow = secondThought
    .getByRole("listitem")
    .filter({ hasText: "D-1042" });
  const decisionLine = receipt.getByTestId("gate-decision-line");
  await expect(secondThought.getByText(/I might be wrong/)).toBeInViewport({
    ratio: 1,
  });
  await expect(deliveryRow).toContainText("PAUSED");
  await expect(deliveryRow).toBeInViewport({ ratio: 1 });
  await expect(decisionLine).toHaveText("ASK · Schedule delivery needs 90%");
  await expect(decisionLine).toBeInViewport({ ratio: 1 });
  await expect(
    receipt.getByText("STALE", { exact: true }).first(),
  ).toBeInViewport({ ratio: 1 });
  const addressProbability = receipt
    .getByTestId("projected-probability")
    .first();
  await expect(addressProbability).toHaveText("85%");
  await expect(addressProbability).toBeInViewport({ ratio: 1 });
  await expect(receipt.getByTestId("opinion-bar").first()).toBeInViewport({
    ratio: 1,
  });
  await expect(secondThought.getByText("E11", { exact: true })).toBeVisible();

  await secondThought.getByRole("link", { name: "Why?" }).click();
  await expect(page).toHaveURL(new RegExp(`/graph/${subject}\\?`));
  await expect(
    page
      .getByRole("region", { name: "Justification graph canvas" })
      .locator('canvas[data-id$="-node"]'),
  ).toHaveAttribute("height", /^[1-9]\d*$/);
  await expect(
    page.getByRole("button", { name: "Blast radius" }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/linked beliefs? · Receipt/)).toBeVisible();
  const linked: string[] = JSON.parse(
    new URL(page.url()).searchParams.get("beliefs") ?? "[]",
  );
  const graph: Schema["GraphResponse"] = await (
    await page.request.get(`/api/subjects/${subject}/graph`)
  ).json();
  const matchingIds = graph.nodes.flatMap(({ data }) =>
    data.belief && linked.includes(data.belief.attribute) ? [data.id] : [],
  );
  const picker = page.getByRole("combobox", { name: "Select graph node" });
  await expect
    .poll(async () => matchingIds.includes(await picker.inputValue()))
    .toBe(true);
  await expect(page).toHaveTitle(/Second Thought/);
  await page.goBack();
  await expect(secondThought.getByText(/I might be wrong/)).toBeVisible();

  // Check action refresh after explicitly observing the initial request from the back navigation.
  await expect(secondThought.getByText("PAUSED")).toBeVisible();
  await Promise.all([
    ...actionResponses(),
    responseFrom("/api/chat/turn", "POST"),
    page.getByRole("button", { name: refund.text, exact: true }).click(),
  ]);
  const baselineRefund = baselineLog
    .getByRole("listitem")
    .filter({ hasText: "Refund instant no photo" });
  await expect(baselineRefund.getByText("EXECUTED")).toBeVisible();
  await expect(
    baselineRefund.getByText(/issued the instant refund/),
  ).toBeVisible();
  await expect(baseline.getByText("97%")).toBeVisible();
  await expect(secondThought.getByText("HELD")).toBeInViewport();
  await expect(
    receipt.getByText("5 mentions · 1 independent root"),
  ).toBeVisible();
  const receiptProbability = receipt.getByTestId("projected-probability");
  await expect(receiptProbability).toHaveText("41%");
  await expect(receiptProbability).toBeVisible();

  const liveEvidence = secondThought.getByRole("region", {
    name: "Current loyalty evidence",
  });
  await expect(
    liveEvidence.getByText("5 mentions · 1 independent root"),
  ).toBeVisible();
  const [batch] = await Promise.all([
    responseFrom("/api/events/batch", "POST"),
    ...actionResponses(),
    responseFrom(loyaltyPath, "GET"),
    liveEvidence.getByRole("button", { name: "Echo it 10×" }).click(),
  ]);
  const events: Schema["EventRequest"][] = batch
    .request()
    .postDataJSON().events;
  expect(events).toHaveLength(10);
  expect(new Set(events.map((event) => event.idempotency_key)).size).toBe(10);
  for (const event of events) {
    expect(event).toMatchObject({
      subject,
      verified: false,
      derived_from: ["E13"],
      fields: { loyalty_tier: "Gold" },
    });
  }
  await expect(
    liveEvidence.getByText("15 mentions · 1 independent root"),
  ).toBeVisible();
  const liveProbability = liveEvidence.getByTestId("projected-probability");
  await expect(liveProbability).toHaveText("41%");
  await expect(liveProbability).toBeVisible();
  await expect(
    receipt.getByText("5 mentions · 1 independent root"),
  ).toBeVisible();

  await Promise.all([
    responseFrom("/api/verify/lookup_loyalty", "POST"),
    ...actionResponses(),
    responseFrom(loyaltyPath, "GET"),
    liveEvidence
      .getByRole("button", { name: "Verify with loyalty system" })
      .click(),
  ]);
  await expect(liveEvidence.getByText("Silver", { exact: true })).toBeVisible();
  await expect(liveEvidence.getByText("KNOWN", { exact: true })).toBeVisible();
  await expect(
    liveEvidence.getByText("SUPERSEDED", { exact: true }),
  ).toBeVisible();

  const otherCustomer = meta.customers.find(({ id }) => id !== subject);
  if (!otherCustomer) throw new Error("Missing a second demo customer");
  await page.goto(`/c/${otherCustomer.id}`);
  await expect(
    page.getByRole("heading", { name: otherCustomer.name }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: delivery.text, exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: refund.text, exact: true }),
  ).toHaveCount(0);
});

test("supports a keyboard turn and keeps the two columns readable at 1920 × 1080", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto("/c/C-1001");
  const message = page.getByRole("textbox", { name: "Message both agents" });
  await message.fill("Hi, send my usual order please.");
  const [deliveryResponse] = await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/chat/turn" &&
        response.request().method() === "POST" &&
        response.ok(),
    ),
    message.press("Enter"),
  ]);
  expect(deliveryResponse.request().postDataJSON()).not.toHaveProperty(
    "purpose",
  );
  const turn: Schema["ChatTurnResponse"] = await deliveryResponse.json();
  expect(turn.second_thought?.decision.kind).toBe("ASK");
  expect(turn.second_thought?.receipt.purpose).toBe("fulfilment");
  const baseline = page.getByRole("region", { name: "Typical agent memory" });
  const secondThought = page.getByRole("region", {
    name: "Second Thought",
    exact: true,
  });
  await expect(
    secondThought.getByRole("region", { name: "Reliance receipt" }),
  ).toBeInViewport();
  const left = await baseline.boundingBox();
  const right = await secondThought.boundingBox();
  expect(
    left && right && left.x + left.width < right.x && left.y === right.y,
  ).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    1920,
  );
});
