import { readFile } from "node:fs/promises";
import { expect, test } from "./support/test";

async function committedRun(suite: "own" | "meme" | "forgeteval") {
  const directory = new URL(`../../../eval/results/${suite}/`, import.meta.url);
  const { run_id } = JSON.parse(
    await readFile(new URL("latest.json", directory), "utf8"),
  );
  return JSON.parse(
    await readFile(new URL(`${run_id}.json`, directory), "utf8"),
  ) as {
    run_id: string;
    model: string;
    mode: string;
    seed: number;
  };
}

test("shows each evaluation tab's committed run provenance next to its metrics", async ({
  page,
}, { project }) => {
  test.skip(
    project.metadata.engine !== "real",
    "requires committed evaluation runs",
  );
  await page.goto("/eval");
  for (const [suite, tab, split] of [
    ["own", "Own suite", "Development"],
    ["meme", "MEME", "Development"],
    ["forgeteval", "ForgetEval", "Deterministic template"],
  ] as const) {
    const run = await committedRun(suite);
    await page.getByRole("tab", { name: tab, exact: true }).click();
    const results = page.getByRole("region", { name: split, exact: true });
    await expect(
      results.getByRole("table", { name: `${split} metrics` }),
    ).toBeVisible();
    const config = results.getByRole("region", { name: "Run configuration" });
    const effectiveModel = suite === "forgeteval" ? "none" : run.model;
    const effectiveMode = suite === "forgeteval" ? "offline" : run.mode;
    await expect(
      config.getByText(effectiveModel, { exact: true }),
    ).toBeVisible();
    await expect(
      config.getByText(effectiveMode, { exact: true }),
    ).toBeVisible();
    if (suite === "forgeteval") {
      await expect(config.getByText(run.mode, { exact: true })).toBeVisible();
      await expect(
        page.getByText(/244\/385 adversarial passes/).first(),
      ).toBeVisible();
    }
    await expect(
      config.getByText(String(run.seed), { exact: true }),
    ).toBeVisible();
    await expect(config.getByText(run.run_id, { exact: true })).toBeVisible();
  }
});

test("labels frozen and rescored held-out metrics independently", async ({
  page,
}, { project }) => {
  test.skip(
    project.metadata.engine !== "real",
    "requires published held-out artifacts",
  );
  await page.goto("/eval");
  await page.getByRole("tab", { name: "Own suite", exact: true }).click();
  const ownSuite = page.getByRole("tabpanel", {
    name: "Own suite",
    exact: true,
  });
  for (const title of ["Held-out original", "Held-out rescored"]) {
    const table = ownSuite.getByRole("table", {
      name: `${title} metrics`,
      exact: true,
    });
    await expect(table).toBeVisible();
    for (const name of ["ECE", "Brier"]) {
      const row = table.getByRole("row").filter({
        has: page.getByRole("rowheader", { name, exact: true }),
      });
      await expect(
        row.getByText(/^\d+(?:\.\d{0,3}[1-9])? \/ \d+$/).first(),
      ).toBeVisible();
    }
    const rows = table.getByRole("rowheader");
    const names = await rows.allTextContents();
    expect(names.indexOf("Brier")).toBe(names.indexOf("ECE") + 1);
    await expect(
      table.getByRole("rowheader", { name: "Positive control rate" }),
    ).toBeVisible();
    await expect(
      table.getByRole("rowheader", { name: "Inconclusive probes" }),
    ).toBeVisible();
  }
});
