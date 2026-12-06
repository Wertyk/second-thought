import { defineConfig } from "@playwright/test";

const deployedUrl = process.env.BASE_URL;
const localUrl = "http://127.0.0.1:8000";
const engine = process.env.E2E_ENGINE ?? "real";
if (engine !== "real" && engine !== "fake") {
  throw new Error("E2E_ENGINE must be real or fake.");
}
const real = engine === "real";
const realSpecs = [
  "about",
  "autoplay",
  "chat",
  "eval",
  "forget",
  "graph",
  "inspector",
  "log",
  "receipts",
  "session",
  "smoke",
  "tour",
];
const realProjects = realSpecs.map((spec) => ({
  name: `real-${spec}`,
  testMatch: `**/${spec}.spec.ts`,
  metadata: { engine, localRealServer: !deployedUrl },
}));

export default defineConfig({
  testDir: "./tests/e2e",
  // Keep the fake engine's shared state and each real project's server serial.
  workers: 1,
  projects: real
    ? [
        ...realProjects,
        ...(!deployedUrl
          ? [
              {
                name: "real-paused",
                testMatch: "**/session.spec.ts",
                grep: /pauses the real live fallback/,
                metadata: { engine, localRealServer: true, paused: true },
              },
            ]
          : []),
      ]
    : [{ name: "fake", metadata: { engine } }],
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
