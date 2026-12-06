import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "vitest";

test("Biome rejects upward imports through aliases and relative paths", () => {
  const shared = fileURLToPath(new URL("../src/shared", import.meta.url));
  const folder = mkdtempSync(join(shared, "layer-check-"));

  try {
    const file = join(folder, "upward.ts");
    writeFileSync(
      file,
      'import "@/routes/about";\n' +
        'export { Route } from "../../routes/eval";\n' +
        'export const loadRoute = () => import("@/routes/calibration");\n',
    );
    const result = spawnSync("biome", ["ci", file], { encoding: "utf8" });

    expect(result.error).toBeUndefined();
    expect(result.status).toBe(1);
    expect(
      result.stderr.match(/lint\/style\/noRestrictedImports/g),
    ).toHaveLength(3);
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});
