import { readFileSync } from "node:fs";
import {
  defaultParseSearch,
  defaultStringifySearch,
} from "@tanstack/react-router";
import { afterEach, expect, test, vi } from "vitest";
import type { ForgetReceipt } from "@/features/forget-receipt/receipt-data";
import {
  type Frame,
  parseTimeline,
  presenterCaption,
  scheduleTimeline,
} from "@/features/tour/timeline";
import {
  clearTour,
  nextBeat,
  readTourSearch,
  stepBy,
} from "@/features/tour/tour-state";

const timeline = parseTimeline(
  JSON.parse(
    readFileSync(
      new URL("../public/video/timeline.json", import.meta.url),
      "utf8",
    ),
  ),
);

test("keeps erasure narration neutral until the delayed signature and probe verdict arrive", () => {
  const erasure = timeline.find(({ requires }) => requires === "erasure");
  const probes = timeline.find(({ requires }) => requires === "probes");
  if (!erasure || !probes) throw new Error("Missing forget result captions");
  const receipt = {
    erased: {
      events_shredded: 3,
      beliefs_revoked: 1,
      vectors_deleted: 5,
      summaries_rewritten: 1,
    },
    leak_probe: { status: "passed", total: 12, leaked: 0 },
  } as ForgetReceipt;
  expect(presenterCaption(erasure)).toBe("Preparing the forget receipt…");
  expect(presenterCaption(probes)).not.toContain("zero leaks");
  expect(presenterCaption(erasure, receipt)).not.toContain("crypto-shredded");
  expect(presenterCaption(probes, receipt)).not.toContain("zero leaks");
  expect(presenterCaption(erasure, receipt, true)).toContain(
    "summary is rewritten",
  );
  expect(presenterCaption(probes, receipt, true)).toContain("zero leaks");

  const inconclusive: ForgetReceipt = {
    ...receipt,
    leak_probe: { ...receipt.leak_probe, status: "inconclusive" },
  };
  expect(presenterCaption(probes, inconclusive, true)).toBe(
    "The signed receipt records the leak-probe verdict.",
  );
});

afterEach(() => vi.useRealTimers());

test("walks the six steps, including the four intermediate views", () => {
  expect(stepBy(1, -1)).toBeUndefined();
  expect(stepBy(2, -1)).toBe(1);
  expect(stepBy(2, 1)).toBe(3);
  expect(stepBy(6, 1)).toBeUndefined();

  const path = [];
  let position = nextBeat({ step: 1 });
  while (position) {
    path.push(position);
    position = nextBeat(position);
  }
  expect(path).toEqual([
    { step: 1, beat: 1 },
    { step: 2 },
    { step: 2, beat: 1 },
    { step: 3 },
    { step: 3, beat: 1 },
    { step: 4 },
    { step: 5 },
    { step: 5, beat: 1 },
    { step: 6 },
  ]);
});

test("round-trips the step, view, run and presenter clock through router search", () => {
  const search = {
    tour: 5,
    beat: 1,
    autoplay: 1,
    tourRun: "synthetic-run",
    tourStarted: 1000,
  };
  const decode = (value: string) => readTourSearch(defaultParseSearch(value));
  expect(decode(defaultStringifySearch(search))).toEqual(search);
  expect(decode("?autoplay=1").autoplay).toBe(1);
  expect(decode("?tour=9&autoplay=true&beat=1&tourStarted=-20")).toEqual(
    clearTour,
  );
  expect(decode("?tour=6&beat=1").beat).toBeUndefined();
});

test("schedules each caption and view on the presenter timeline", () => {
  vi.useFakeTimers();
  vi.setSystemTime(10_000);
  const last = timeline.at(-1);
  if (!last) throw new Error("Missing the final presenter segment.");
  const duration = last.start_ms + last.duration_ms;
  expect(duration).toBeGreaterThanOrEqual(85_000);
  expect(duration).toBeLessThanOrEqual(95_000);
  const frames: Frame[] = [];
  const stop = scheduleTimeline(timeline, Date.now(), (frame) =>
    frames.push(frame),
  );

  expect(frames).toEqual([{ segment: timeline[0], finished: false }]);
  vi.advanceTimersByTime(duration - 1);
  expect(frames).toEqual(
    timeline.map((segment) => ({ segment, finished: false })),
  );
  vi.advanceTimersByTime(1);
  expect(frames.at(-1)).toEqual({ segment: last, finished: true });
  stop();
});

test("resumes autoplay at the elapsed caption and cancels future cues on exit", () => {
  vi.useFakeTimers();
  const segment = timeline.find(({ step }) => step === 2);
  if (!segment) throw new Error("Missing the first loyalty segment.");
  const started = 20_000;
  vi.setSystemTime(started + segment.start_ms + 1);
  const onFrame = vi.fn<(frame: Frame) => void>();
  const stop = scheduleTimeline(timeline, started, onFrame);
  expect(onFrame).toHaveBeenCalledExactlyOnceWith({
    segment,
    finished: false,
  });
  stop();
  vi.advanceTimersByTime(90_000);
  expect(onFrame).toHaveBeenCalledTimes(1);
});
