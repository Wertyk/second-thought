import { expect, test } from "./support/test";

test("renders all three architecture paths as ordered steps", async ({
  page,
}) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Memory that knows it might be wrong" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Calibration", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Calibration", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "About", exact: true }).click();
  for (const [title, step, description] of [
    [
      "Writing evidence",
      "Encrypted event ledger",
      /encrypted event ledger.*independent roots.*pauses unsafe actions/,
    ],
    [
      "Retrieving memory",
      "Exclude forgotten and restricted evidence",
      /candidate beliefs.*excludes forgotten and restricted evidence.*reliance receipt/,
    ],
    [
      "Forgetting memory",
      "Issue a signed forget receipt",
      /preview.*destroys keys.*leak probes.*signed forget receipt/,
    ],
  ] as const) {
    const path = page.getByRole("region", { name: title });
    await expect(path).toHaveAccessibleDescription(description);
    const list = path.locator("ol");
    await expect(list.getByRole("listitem")).toHaveCount(5);
    await expect(
      list.getByRole("heading", { name: step, exact: true }),
    ).toBeVisible();
  }
});
