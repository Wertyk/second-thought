import { test as base, expect } from "@playwright/test";
import { withRealServer } from "./real-server";

export const test = base.extend<
  Record<never, never>,
  { realServer: string | undefined }
>({
  realServer: [
    // biome-ignore lint/correctness/noEmptyPattern: Playwright requires destructured fixture dependencies.
    async ({}, use, { project }) => {
      if (project.metadata.localRealServer) {
        await withRealServer(use);
      } else {
        await use(undefined);
      }
    },
    { scope: "worker", timeout: 75_000 },
  ],
  baseURL: async ({ baseURL, realServer }, use) => {
    await use(realServer ?? baseURL);
  },
});

export { expect };
