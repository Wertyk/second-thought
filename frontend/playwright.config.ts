import { defineConfig } from "@playwright/test";

const deployedUrl = process.env.BASE_URL;
const localUrl = "http://127.0.0.1:8000";
const real = process.env.E2E_ENGINE === "real";
const realSpecs = ["graph", "forget", "session", "autoplay", "tour"];

export default defineConfig({
  testDir: "./tests/e2e",
  // Keep the fake engine's shared state and each real project's server serial.
  workers: 1,
  projects: real
    ? realSpecs.map((spec) => ({
        name: `real-${spec}`,
        testMatch: `**/${spec}.spec.ts`,
        metadata: { localRealServer: !deployedUrl },
      }))
    : [{ name: "fake" }],
  globalSetup:
    real && !deployedUrl ? "./tests/e2e/support/build-real.ts" : undefined,
  use: {
    baseURL: deployedUrl || localUrl,
    browserName: "chromium",
  },
  webServer:
    deployedUrl || real
      ? undefined
      : {
          command: "make frontend-build && make dev-fake",
          cwd: "..",
          url: `${localUrl}/readyz`,
          timeout: 120_000,
        },
});
