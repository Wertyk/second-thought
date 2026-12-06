// @vitest-environment jsdom

import { QueryClient } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, test, vi } from "vitest";
import {
  asOfQuery,
  graphQuery,
  type Snapshot,
} from "@/features/graph/graph-data";
import type { Graph } from "@/features/graph/graph-model";
import { Timeline } from "@/features/graph/timeline";
import type { components } from "@/shared/api/schema";

const { fetchLedger } = vi.hoisted(() => ({
  fetchLedger: vi.fn<(request: Request) => Promise<Response>>(),
}));

vi.mock("@/shared/api/client", async (importOriginal) => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    ...(await importOriginal<typeof import("@/shared/api/client")>()),
    api: createClient({ baseUrl: "https://ledger.test", fetch: fetchLedger }),
  };
});

const now = "2026-12-06T09:00:00+03:00";
const firstValid = "2026-11-13T09:10:00Z";
const firstRecorded = "2026-11-14T06:00:00Z";
const move = "2026-11-21T13:40:00Z";

function event(
  id: string,
  observed_at: string,
  recorded_at = observed_at,
): components["schemas"]["Event"] {
  return {
    id,
    channel: "voice",
    who: "customer",
    subject: "C-test",
    status: "recorded",
    observed_at,
    recorded_at,
    verified: true,
    purposes: [],
  };
}

const latest: Graph = {
  nodes: [],
  edges: [],
  subject: "C-test",
  valid_at: now,
  tx_at: now,
  timeline: [
    event("E2", move),
    event("E1", firstValid, firstRecorded),
    event("E3", move),
    event("Future", "2026-12-07T06:00:00Z"),
  ],
};

function renderTimeline() {
  const changes: (Snapshot | undefined)[] = [];
  function Harness() {
    const [snapshot, setSnapshot] = useState<Snapshot>();
    return (
      <Timeline
        latest={latest}
        snapshot={snapshot}
        busy={false}
        onChange={(snapshot) => {
          changes.push(snapshot);
          setSnapshot(snapshot);
        }}
      />
    );
  }
  render(<Harness />);
  return { changes, slider: screen.getByRole<HTMLInputElement>("slider") };
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  fetchLedger.mockReset();
});

test("snaps to ledger events and sends both snapshot times to graph and as-of queries", async () => {
  const { slider, changes } = renderTimeline();
  expect(slider.getAttribute("step")).toBe("1");
  expect(slider.getAttribute("max")).toBe("2");
  expect(slider.getAttribute("aria-valuetext")).toContain("Latest · Dec 6");

  fireEvent.change(slider, { target: { value: "0" } });
  expect(slider.getAttribute("aria-valuetext")).toBe("E1 · Nov 13, 12:10");
  expect(changes.at(-1)).toEqual({
    valid_at: firstValid,
    tx_at: firstRecorded,
  });
  const ledger = new QueryClient();
  fetchLedger.mockImplementation(async (request) => {
    const url = new URL(request.url);
    return Response.json(
      url.pathname.endsWith("/graph")
        ? latest
        : {
            subject: "C-test",
            attribute: "home_city",
            belief: null,
            current: null,
            changed: false,
            valid_at: firstValid,
            tx_at: firstRecorded,
          },
    );
  });
  await Promise.all([
    ledger.fetchQuery(graphQuery("C-test", changes.at(-1))),
    ledger.fetchQuery(asOfQuery("C-test", "home_city", changes.at(-1))),
  ]);
  const urls = fetchLedger.mock.calls.map(([request]) => new URL(request.url));
  expect(
    urls.map(({ pathname, searchParams }) => [
      pathname,
      Object.fromEntries(searchParams),
    ]),
  ).toEqual([
    [
      "/api/subjects/C-test/graph",
      { valid_at: firstValid, tx_at: firstRecorded },
    ],
    [
      "/api/subjects/C-test/asof",
      { attribute: "home_city", valid_at: firstValid, tx_at: firstRecorded },
    ],
  ]);

  fireEvent.change(screen.getByLabelText("As-of date"), {
    target: { value: "2026-11-20" },
  });
  expect(slider.getAttribute("aria-valuetext")).toBe("Nov 20, 09:00");
  expect(changes.at(-1)).toEqual({
    valid_at: "2026-11-20T09:00:00+03:00",
    tx_at: "2026-11-20T09:00:00+03:00",
  });
  fireEvent.change(slider, { target: { value: "2" } });
  expect(slider.getAttribute("aria-valuetext")).toBe("E2, E3 · Nov 21, 16:40");
  ledger.clear();
});

test("plays from the first ledger tick, pauses, and stops when it returns to latest", () => {
  vi.useFakeTimers();
  const { slider, changes } = renderTimeline();
  fireEvent.click(screen.getByRole("button", { name: "Play" }));
  expect(slider.value).toBe("0");
  fireEvent.click(screen.getByRole("button", { name: "Pause" }));
  act(() => vi.advanceTimersByTime(1800));
  expect(changes).toHaveLength(1);
  expect(slider.value).toBe("0");

  fireEvent.click(screen.getByRole("button", { name: "Play" }));
  act(() => vi.advanceTimersByTime(900));
  expect(slider.value).toBe("1");
  expect(changes.at(-1)).toEqual({ valid_at: move, tx_at: move });
  act(() => vi.advanceTimersByTime(900));
  expect(slider.value).toBe("2");
  expect(changes.at(-1)).toBeUndefined();
  expect(screen.getByRole("button", { name: "Play" })).toBeDefined();
});
