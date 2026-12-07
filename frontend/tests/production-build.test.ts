// @vitest-environment jsdom
import { execFileSync } from "node:child_process";
import { globSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, expect, test } from "vitest";

const scratch = mkdtempSync(join(tmpdir(), "second-thought-build-"));
const dist = join(scratch, "dist");

beforeAll(() => {
  execFileSync(
    process.execPath,
    [
      "--input-type=module",
      "--eval",
      `import { build } from "vite";
       await build({ cacheDir: process.argv[1], build: { outDir: process.argv[2] } });`,
      join(scratch, "cache"),
      dist,
    ],
    { stdio: "pipe" },
  );
}, 30_000);

afterAll(() => rmSync(scratch, { recursive: true, force: true }));

test("the production build ships the full license of each bundled font", () => {
  for (const font of ["inter", "jetbrains-mono", "newsreader"]) {
    const expected = readFileSync(
      `node_modules/@fontsource-variable/${font}/LICENSE`,
      "utf8",
    );
    expect(readFileSync(join(dist, "licenses", `${font}.txt`), "utf8")).toBe(
      expected,
    );
  }
});

test("production CSS does not inline fonts as data URLs", () => {
  const stylesheets = globSync("**/*.css", { cwd: dist });
  expect(stylesheets.length).toBeGreaterThan(0);

  const dataFontUrl =
    /\burl\(\s*["']?data:(?:font\/|application\/(?:x-)?font)/i;
  const dataFontFace = /@font-face\s*\{[^}]*\burl\(\s*["']?data:/i;
  const stylesheetsWithInlineFonts = stylesheets.filter((file) => {
    const css = readFileSync(join(dist, file), "utf8");
    return dataFontUrl.test(css) || dataFontFace.test(css);
  });
  expect(stylesheetsWithInlineFonts).toEqual([]);
});

test("production HTML loads same-origin assets and has no inline scripts", () => {
  const page = new DOMParser().parseFromString(
    readFileSync(join(dist, "index.html"), "utf8"),
    "text/html",
  );
  expect(page.querySelector("script[src]")).not.toBeNull();
  expect(page.querySelector('link[rel="stylesheet"]')).not.toBeNull();
  expect(page.querySelector("script:not([src])")).toBeNull();
  const origin = "https://demo.test";
  for (const asset of page.querySelectorAll("[src], [href]")) {
    const path = asset.getAttribute("src") ?? asset.getAttribute("href") ?? "";
    expect(new URL(path, origin).origin).toBe(origin);
  }
});
