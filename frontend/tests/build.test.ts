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
  css?: string[];
  assets?: string[];
};

test("the production build bundles local fonts and keeps graph and chart renderers lazy", () => {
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
    const graph = "src/routes/graph.$customer.tsx?tsr-split=component";
    const calibration = "src/routes/calibration.tsx?tsr-split=component";
    const chart = "src/features/calibration/reliability-chart.tsx";
    const cytoscape = Object.keys(manifest).find((key) =>
      key.startsWith("_cytoscape-"),
    );
    expect(cytoscape).toBeDefined();
    for (const route of [about, graph, calibration, chart]) {
      expect(manifest[route]?.isDynamicEntry).toBe(true);
    }
    expect(manifest[calibration]?.dynamicImports).toContain(chart);
    expect(
      Object.keys(manifest).filter((key) => key.includes("mermaid")),
    ).toEqual([]);

    const entry = manifest["index.html"];
    const styles =
      entry?.css
        ?.map((file) => readFileSync(join(output, file), "utf8"))
        .join("") ?? "";
    expect(styles).not.toMatch(/url\(["']?https?:/);
    for (const family of ["inter", "newsreader", "jetbrains-mono"]) {
      const file = entry?.assets?.find((asset) =>
        asset.startsWith(`assets/${family}-latin-`),
      );
      expect(file).toMatch(/\.woff2$/);
      expect(styles).toContain(`/${file}`);
    }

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
    for (const route of [about, graph, calibration, chart, cytoscape ?? ""]) {
      expect(initial.has(route)).toBe(false);
    }
    expect(reachable(graph, false).has(cytoscape ?? "")).toBe(true);
    expect(reachable("index.html", true, graph).has(cytoscape ?? "")).toBe(
      false,
    );
    expect(reachable("index.html", true, calibration).has(chart)).toBe(false);
  } finally {
    rmSync(output, { recursive: true, force: true });
  }
}, 30_000);
