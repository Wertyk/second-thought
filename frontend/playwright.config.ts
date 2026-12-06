import { defineConfig } from "@playwright/test";

const deployedUrl = process.env.BASE_URL;
const localUrl = "http://127.0.0.1:8000";

export default defineConfig({
  testDir: "./tests/e2e",
  // The demo engine shares one mutable session across browser contexts.
  workers: 1,
  use: {
    baseURL: deployedUrl || localUrl,
    browserName: "chromium",
  },
  webServer: deployedUrl
    ? undefined
    : {
        command: "make frontend-build && make dev-fake",
        cwd: "..",
        url: `${localUrl}/readyz`,
        timeout: 120_000,
      },
});
