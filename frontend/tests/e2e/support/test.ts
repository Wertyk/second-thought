import { test as base, expect } from "@playwright/test";
import { withRealServer } from "./real-server";

export const test = base.extend<Record<never, never>, { targetURL: string }>({
  targetURL: [
    // biome-ignore lint/correctness/noEmptyPattern: Playwright requires destructured fixture dependencies.
    async ({}, use, { project }) => {
      const checkTarget = async (target: string) => {
        const response = await fetch(new URL("/api/meta", target));
        expect(response.ok, `Could not read /api/meta from ${target}`).toBe(
          true,
        );
        const { engine } = await response.json();
        expect(engine, `Unexpected engine at ${target}`).toBe(
          project.metadata.engine,
        );
        await use(target);
      };
      if (project.metadata.localRealServer) {
        await withRealServer(checkTarget, project.metadata.paused === true);
      } else {
        const target = project.use.baseURL;
        if (!target)
          throw new Error("No baseURL configured for the e2e target.");
        await checkTarget(target);
      }
    },
    { scope: "worker", timeout: 75_000, auto: true },
  ],
  baseURL: async ({ targetURL }, use) => {
    await use(targetURL);
  },
});

export { expect };
