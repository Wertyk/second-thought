import { type ChildProcess, spawn } from "node:child_process";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import type { Readable } from "node:stream";

export const projectRoot = resolve(import.meta.dirname, "../../../..");

function waitForServer(
  server: ChildProcess,
  output: Readable,
): Promise<string> {
  const lines = createInterface({ input: output });
  let timeout: ReturnType<typeof setTimeout>;
  const ready = new Promise<string>((resolve, reject) => {
    timeout = setTimeout(
      () => reject(new Error("Real engine startup timed out.")),
      60_000,
    );
    server.once("error", reject);
    server.once("close", (code, signal) =>
      reject(
        new Error(`Real engine exited before startup (${signal ?? code}).`),
      ),
    );
    lines.on("line", (line) => {
      process.stderr.write(`${line}\n`);
      const address = /Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/.exec(
        line,
      )?.[1];
      if (address) resolve(address);
    });
  });
  return ready.finally(() => clearTimeout(timeout));
}

export async function withRealServer(
  use: (baseURL: string) => Promise<void>,
  paused: boolean,
) {
  const varDir = join(projectRoot, "var");
  await mkdir(varDir, { recursive: true });
  const dataDir = await mkdtemp(join(varDir, "e2e-real-"));
  const server = spawn(
    "uv",
    [
      "run",
      "--locked",
      "--no-env-file",
      "uvicorn",
      "second_thought.interfaces.http.app:create_app",
      "--factory",
      "--host",
      "127.0.0.1",
      "--port",
      "0",
      "--workers",
      "1",
      "--no-use-colors",
      "--no-access-log",
    ],
    {
      cwd: projectRoot,
      // Uvicorn's lifespan builds the seed template in this run's empty directory.
      env: {
        ...process.env,
        DATA_DIR: dataDir,
        ENGINE: "real",
        // Only local budgeted live mode can pause when a visitor has no judge access.
        PUBLIC_DEMO: paused ? "false" : "true",
        EMBED_PROBE: "0",
        DEMO_NOW: "2026-12-06T09:00:00+03:00",
        LLM_MODE: "replay",
        REPLAY_MISS: paused ? "live" : "offline",
        LLM_DAILY_BUDGET_USD: "0",
        LLM_SESSION_CALLS: "0",
      },
      stdio: ["ignore", "inherit", "pipe"],
    },
  );
  const closed = new Promise((resolve) => server.once("close", resolve));

  try {
    await use(await waitForServer(server, server.stderr));
  } finally {
    server.kill("SIGTERM");
    const forceStop = setTimeout(() => server.kill("SIGKILL"), 5_000);
    try {
      await closed;
    } finally {
      clearTimeout(forceStop);
      await rm(dataDir, { recursive: true, force: true });
    }
  }
}
