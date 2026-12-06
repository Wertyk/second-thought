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
    await expect(config.getByText(run.model, { exact: true })).toBeVisible();
    await expect(config.getByText(run.mode, { exact: true })).toBeVisible();
    await expect(
      config.getByText(String(run.seed), { exact: true }),
    ).toBeVisible();
    await expect(config.getByText(run.run_id, { exact: true })).toBeVisible();
  }
});
