import { expect, test } from "./support/test";

test("renders all three architecture diagrams and only loads Mermaid on About", async ({
  page,
}) => {
  const requested: string[] = [];
  page.on("request", (request) =>
    requested.push(new URL(request.url()).pathname),
  );
  const mermaidRequests = () =>
    requested.filter((path) => /\/assets\/mermaid[^/]+\.js$/.test(path));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Memory that knows it might be wrong" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Calibration", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Calibration", exact: true }),
  ).toBeVisible();
  expect(mermaidRequests()).toEqual([]);
  await page.getByRole("link", { name: "About", exact: true }).click();
  for (const [title, node, description] of [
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
    const figure = page.getByRole("figure", { name: title });
    await expect(figure).toHaveAccessibleDescription(description);
    const diagram = figure.locator("svg");
    await expect(diagram).toBeVisible();
    // Wrapped SVG tspans can collapse word boundaries in textContent.
    await expect
      .poll(async () =>
        (await diagram.locator(".node text").allTextContents()).map((label) =>
          label.replaceAll(/\s+/g, ""),
        ),
      )
      .toContain(node.replaceAll(/\s+/g, ""));
  }
  expect(mermaidRequests()).toHaveLength(1);
});
