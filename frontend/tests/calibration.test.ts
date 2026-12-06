import { expect, test } from "vitest";
import {
  calibrationComparison,
  calibrationSeries,
  calibrationVerdict,
} from "@/features/calibration/calibration-data";
import type { components } from "@/shared/api/schema";

const series: components["schemas"]["CalibrationSeries"] = {
  source: "eval",
  run_id: "dev-synthetic-001",
  agent: "baseline",
  ece: 0.26,
  brier: 0.42,
  bins: [
    { low: 0, high: 0.1, n: 0, mean_confidence: 0, observed_frequency: 0 },
    {
      low: 0.3,
      high: 0.4,
      n: 2,
      mean_confidence: 0.39,
      observed_frequency: 0.5,
    },
    { low: 0.9, high: 1, n: 3, mean_confidence: 0.98, observed_frequency: 0 },
  ],
};

test("maps populated bins to chart coordinates and retains empty bin counts", () => {
  const mapped = calibrationSeries(series);
  expect(mapped.points).toEqual([
    { x: 0.39, y: 0.5, n: 2, range: "30%–40%" },
    { x: 0.98, y: 0, n: 3, range: "90%–100%" },
  ]);
  expect(mapped.bins.map(({ n }) => n)).toEqual([0, 2, 3]);
  expect(mapped).toMatchObject({ n: 5, ece: 0.26, brier: 0.42 });
});

test("labels policy, session and published run distinctly", () => {
  expect(calibrationSeries(series).title).toBe(
    "Naive · Published eval · dev-synthetic-001",
  );
  const session = calibrationSeries({
    ...series,
    agent: "second_thought",
    source: "session",
    run_id: null,
  });
  expect(session.title).toBe("Second Thought · Session");
  expect(session.key).not.toBe(calibrationSeries(series).key);
});

test("compares matching published runs and reports each metric independently", () => {
  const unrelated = calibrationSeries({ ...series, run_id: "other-run" });
  const baseline = calibrationSeries(series);
  const thought = calibrationSeries({
    ...series,
    agent: "second_thought",
    brier: 0.18,
    ece: 0.32,
  });
  const comparison = calibrationComparison([unrelated, thought, baseline]);
  expect(comparison).toEqual({ thought, baseline });
  expect(baseline.pointStyle).toBe("circle");
  expect(thought.pointStyle).toBe("rect");
  expect(calibrationVerdict(thought.brier, baseline.brier)).toBe("We win");
  expect(calibrationVerdict(thought.ece, baseline.ece)).toBe("We lose");
  expect(calibrationComparison([unrelated, thought])).toBeUndefined();
});
