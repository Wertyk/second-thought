import type { APIRequestContext } from "@playwright/test";
import type { components } from "@/shared/api/schema";
import { expect, test } from "./support/test";

type Schema = components["schemas"];

async function seededSubjectPath(request: APIRequestContext) {
  const response = await request.get("/api/meta");
  expect(response.ok()).toBe(true);
  const meta: Schema["MetaResponse"] = await response.json();
  if (test.info().project.name === "real-forget") {
    expect(meta.engine).toBe("real");
  }
  test.skip(meta.engine !== "real", "requires the real engine");
  const subject = meta.suggestions?.find(({ id }) => id === "T3")?.subject;
  if (!subject) throw new Error("Missing the seeded forget scenario");
  return `/api/subjects/${subject}`;
}

test("a real engine previews, erases, and verifies a disclosure", async ({
  request,
}) => {
  const endpoint = await seededSubjectPath(request);
  const data = { target: "health_condition" };
  const preview = await request.post(`${endpoint}/forget/preview`, { data });
  expect(preview.ok()).toBe(true);
  const plan: Schema["ForgetPreview"] = await preview.json();
  expect(plan.counts.events_shredded).toBe(3);
  expect(plan.affected_events).toEqual(["E04", "E05", "E06"]);

  const erased = await request.post(`${endpoint}/forget`, { data });
  expect(erased.ok()).toBe(true);
  const { receipt }: Schema["ForgetResponse"] = await erased.json();
  expect(receipt.hygiene.storage_hits).toBe(0);
  expect(receipt.leak_probe).toMatchObject({
    status: "passed",
    total: 12,
    leaked: 0,
    positive_control: 8,
  });

  const result = await request.post("/api/receipts/verify", {
    data: { receipt },
  });
  expect(result.ok()).toBe(true);
  expect(await result.json()).toEqual({ id: receipt.id, valid: true });
  const inspector = await request.get(`${endpoint}/inspector`);
  expect(inspector.ok()).toBe(true);
  expect(await inspector.text()).not.toMatch(/diabet/i);
});

test("a control without visible evidence reports an inconclusive receipt", async ({
  page,
}) => {
  const endpoint = await seededSubjectPath(page.request);
  const clock = await page.request.post("/api/clock", {
    // The historical replay case erases the seed before its evidence is visible.
    data: { now: "2025-12-06T09:00:00+03:00" },
  });
  expect(clock.ok()).toBe(true);
  const erased = await page.request.post(`${endpoint}/forget`, {
    data: { kind: "subject" },
  });
  expect(erased.ok()).toBe(true);
  const { receipt }: Schema["ForgetResponse"] = await erased.json();
  expect(receipt.leak_probe).toMatchObject({
    status: "inconclusive",
    total: 12,
    leaked: 0,
    positive_control: 0,
  });

  await page.goto(`/receipts/${receipt.id}`);
  const probes = page.getByRole("region", { name: "Leak probes" });
  await expect(
    probes.getByText("Inconclusive", { exact: true }).first(),
  ).toBeVisible();
  await expect(
    probes.getByText(
      "The probe run could not establish a reliable post-forget result.",
    ),
  ).toBeVisible();
  await expect(probes.getByText("Passed", { exact: true })).toHaveCount(0);
  await expect(probes.getByText("0/12 leaked", { exact: true })).toHaveCount(0);
});
