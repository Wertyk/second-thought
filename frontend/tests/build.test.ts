import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "vitest";

type Chunk = {
  file: string;
  isDynamicEntry?: boolean;
  imports?: string[];
  dynamicImports?: string[];
};

test("the production build loads Mermaid exclusively through the lazy About route", () => {
  const frontend = fileURLToPath(new URL("../", import.meta.url));
  const scratch = fileURLToPath(new URL("../../var/", import.meta.url));
  mkdirSync(scratch, { recursive: true });
  const output = mkdtempSync(join(scratch, "frontend-build-test-"));
  try {
    execFileSync("pnpm", ["exec", "vite", "build", "--outDir", output], {
      cwd: frontend,
      stdio: "pipe",
    });
    const manifest: Record<string, Chunk> = JSON.parse(
      readFileSync(join(output, ".vite", "manifest.json"), "utf8"),
    );
    const about = "src/routes/about.tsx?tsr-split=component";
    const aboutChunk = manifest[about];
    expect(aboutChunk?.isDynamicEntry).toBe(true);
    const isMermaid = (key: string) => key.includes("/mermaid/dist/");
    const renderer = aboutChunk?.dynamicImports?.find(isMermaid);
    expect(renderer).toBeDefined();
    expect(manifest[renderer ?? ""]?.file).toMatch(/^assets\/mermaid/);

    function reachable(start: string, followDynamic: boolean, skip?: string) {
      const visited = new Set<string>();
      const queue = [start];
      for (const key of queue) {
        if (key === skip || visited.has(key)) continue;
        visited.add(key);
        const chunk = manifest[key];
        queue.push(...(chunk?.imports ?? []));
        if (followDynamic) queue.push(...(chunk?.dynamicImports ?? []));
      }
      return visited;
    }

    const initial = reachable("index.html", false);
    expect(initial.has(about)).toBe(false);
    const otherRoutes = reachable("index.html", true, about);
    expect(
      otherRoutes.has("src/routes/c.$customer.tsx?tsr-split=component"),
    ).toBe(true);
    expect([...otherRoutes].filter(isMermaid)).toEqual([]);
  } finally {
    rmSync(output, { recursive: true, force: true });
  }
}, 30_000);
