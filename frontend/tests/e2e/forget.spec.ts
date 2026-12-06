import { expect, test } from "./support/test";

test("a real engine previews, erases, and verifies a disclosure", async ({
  request,
}) => {
  const meta = await request.get("/api/meta");
  expect(meta.ok()).toBe(true);
  test.skip((await meta.json()).engine !== "real", "requires the real engine");

  const subject = `e2e-forgetting-${crypto.randomUUID()}`;
  const event = await request.post("/api/events", {
    data: {
      channel: "whatsapp",
      subject,
      fields: { health_condition: "synthetichealthsentinel" },
    },
  });
  expect(event.ok()).toBe(true);

  const endpoint = `/api/subjects/${subject}`;
  const data = { target: "health_condition" };
  const preview = await request.post(`${endpoint}/forget/preview`, { data });
  expect(preview.ok()).toBe(true);
  expect((await preview.json()).counts.events_shredded).toBe(1);

  const erased = await request.post(`${endpoint}/forget`, { data });
  expect(erased.ok()).toBe(true);
  const { receipt } = await erased.json();
  expect(receipt.hygiene.storage_hits).toBe(0);
  expect(receipt.leak_probe).toMatchObject({
    status: "passed",
    total: 12,
    leaked: 0,
  });

  const result = await request.post("/api/receipts/verify", {
    data: { receipt },
  });
  expect(await result.json()).toEqual({ id: receipt.id, valid: true });
  const inspector = await request.get(`${endpoint}/inspector`);
  expect(await inspector.text()).not.toContain("synthetichealthsentinel");
});
