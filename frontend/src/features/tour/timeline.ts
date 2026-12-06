import { nextBeat, type Position, positionOrder } from "./tour-state";

export type Segment = Position & {
  start_ms: number;
  duration_ms: number;
  caption: string;
};

export type Frame = { segment: Segment; finished: boolean };

export function parseTimeline(input: unknown): Segment[] {
  const segments =
    input && typeof input === "object" && "segments" in input
      ? input.segments
      : undefined;
  if (!Array.isArray(segments) || !segments.length) {
    throw new Error("The presenter timeline has no segments.");
  }
  let end = 0;
  let previous: Position = { step: 1 };
  const timeline = segments.map((segment, index): Segment => {
    const next = index === 0 ? undefined : nextBeat(previous);
    if (
      !segment ||
      !Number.isInteger(segment.step) ||
      (segment.beat !== undefined && segment.beat !== 1) ||
      (positionOrder(segment) !== positionOrder(previous) &&
        (!next || positionOrder(segment) !== positionOrder(next))) ||
      segment.start_ms !== end ||
      !Number.isSafeInteger(segment.duration_ms) ||
      segment.duration_ms <= 0 ||
      typeof segment.caption !== "string" ||
      !segment.caption.trim()
    ) {
      throw new Error("The presenter timeline contains an invalid segment.");
    }
    end += segment.duration_ms;
    previous = segment;
    return segment;
  });
  if (previous.step !== 6) {
    throw new Error("The presenter timeline must include all six steps.");
  }
  return timeline;
}

export function scheduleTimeline(
  timeline: Segment[],
  startedAt: number,
  onFrame: (frame: Frame) => void,
) {
  let timeout: ReturnType<typeof setTimeout>;
  function tick() {
    const elapsed = Math.max(0, Date.now() - startedAt);
    const index = timeline.findIndex(
      (segment) => elapsed < segment.start_ms + segment.duration_ms,
    );
    const segment = timeline[index < 0 ? timeline.length - 1 : index];
    if (!segment) return;
    onFrame({ segment, finished: index < 0 });
    if (index >= 0) {
      timeout = setTimeout(
        tick,
        startedAt + segment.start_ms + segment.duration_ms - Date.now(),
      );
    }
  }
  tick();
  return () => clearTimeout(timeout);
}
