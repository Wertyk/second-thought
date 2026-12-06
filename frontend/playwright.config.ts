import { defineConfig } from "@playwright/test";

const deployedUrl = process.env.BASE_URL;
const localUrl = "http://127.0.0.1:8000";
const realGraph = process.env.E2E_ENGINE === "real";

export default defineConfig({
  testDir: "./tests/e2e",
  // The demo engine shares one mutable session across browser contexts.
  workers: 1,
  testMatch: realGraph ? "**/graph.spec.ts" : undefined,
  use: {
    baseURL: deployedUrl || localUrl,
    browserName: "chromium",
  },
  webServer: deployedUrl
    ? undefined
    : {
        command: realGraph
          ? "make frontend-build && uv run --locked second-thought seed && make run"
          : "make frontend-build && make dev-fake",
        env: realGraph
          ? {
              ENGINE: "real",
              LLM_MODE: "offline",
              DATA_DIR: "var/e2e-graph-real",
            }
          : undefined,
        cwd: "..",
        url: `${localUrl}/readyz`,
        timeout: 120_000,
      },
});
