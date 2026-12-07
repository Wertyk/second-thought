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

test("the public build loads without CSP violations and serves the font notices", async ({
  page,
}, { project }) => {
  test.skip(project.metadata.engine !== "real", "requires the public build");

  const violations: string[] = [];
  await page.exposeFunction("recordPolicyViolation", (directive: string) => {
    violations.push(directive);
  });
  await page.addInitScript(() => {
    const record = (
      window as Window & { recordPolicyViolation?: (directive: string) => void }
    ).recordPolicyViolation;
    document.addEventListener("securitypolicyviolation", (event) => {
      record?.(event.effectiveDirective);
    });
  });

  const response = await page.goto("/calibration");
  expect(response?.headers()["content-security-policy"]).toContain(
    "frame-ancestors 'none'",
  );
  await expect(page.locator("canvas")).toBeVisible();
  await page.getByRole("link", { name: "About", exact: true }).click();
  for (const name of ["Inter", "JetBrains Mono", "Newsreader"]) {
    const link = page.getByRole("link", { name, exact: true });
    await expect(link).toBeVisible();
    const href = await link.getAttribute("href");
    if (!href) throw new Error(`Missing notice link for ${name}`);
    const notice = await page.request.get(href);
    expect(notice.ok()).toBe(true);
    expect(notice.headers()["content-type"]).toContain("text/plain");
    expect(await notice.text()).toContain("SIL OPEN FONT LICENSE");
  }
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  expect(violations).toEqual([]);
});
