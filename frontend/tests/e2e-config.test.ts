import { afterEach, expect, test, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

test.each([undefined, "http://127.0.0.1:8080"])(
  "defaults to the real browser matrix when BASE_URL is %s",
  async (baseURL) => {
    vi.stubEnv("E2E_ENGINE", undefined);
    vi.stubEnv("BASE_URL", baseURL);
    const { default: config } = await import("../playwright.config");
    const projects = config.projects ?? [];
    expect(projects.map(({ name }) => name)).toEqual(
      expect.arrayContaining([
        "real-chat",
        "real-inspector",
        "real-forget",
        "real-receipts",
        "real-log",
      ]),
    );
    for (const project of projects) {
      expect(project.metadata).toMatchObject({
        engine: "real",
        localRealServer: !baseURL,
      });
    }
    expect(config.use?.baseURL).toBe(baseURL ?? "http://127.0.0.1:8000");
    expect(config.webServer).toBeUndefined();
  },
);

test("keeps an explicit fake UI project with a fake-engine target check", async () => {
  vi.stubEnv("E2E_ENGINE", "fake");
  vi.stubEnv("BASE_URL", undefined);
  const { default: config } = await import("../playwright.config");
  expect(config.projects).toEqual([
    { name: "fake", metadata: { engine: "fake" } },
  ]);
  expect(config.webServer).toMatchObject({
    command: "make frontend-build && make dev-fake",
  });
});
