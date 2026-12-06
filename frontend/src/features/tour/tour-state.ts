export type Step = 1 | 2 | 3 | 4 | 5 | 6;
export type Position = { step: Step; beat?: 1 };

export type TourSearch = {
  tour?: Step;
  beat?: 1;
  autoplay?: 1;
  tourRun?: string;
  tourStarted?: number;
};

export const tourKeys = [
  "tour",
  "beat",
  "autoplay",
  "tourRun",
  "tourStarted",
] as const;

export const clearTour: TourSearch = {
  tour: undefined,
  beat: undefined,
  autoplay: undefined,
  tourRun: undefined,
  tourStarted: undefined,
};

function stepNumber(value: unknown): Step | undefined {
  switch (value) {
    case 1:
    case 2:
    case 3:
    case 4:
    case 5:
    case 6:
      return value;
    default:
      return undefined;
  }
}

export function readTourSearch(search: Record<string, unknown>): TourSearch {
  const tour = stepNumber(search.tour);
  return {
    tour,
    beat: search.beat === 1 && tour && tour !== 4 && tour !== 6 ? 1 : undefined,
    autoplay: search.autoplay === 1 ? 1 : undefined,
    tourRun: typeof search.tourRun === "string" ? search.tourRun : undefined,
    tourStarted:
      typeof search.tourStarted === "number" &&
      Number.isFinite(search.tourStarted) &&
      search.tourStarted > 0
        ? search.tourStarted
        : undefined,
  };
}

export function stepBy(step: Step, direction: -1 | 1) {
  return stepNumber(step + direction);
}

export function positionOrder({ step, beat }: Position) {
  return step * 2 + (beat ?? 0);
}

export function nextBeat(position: Position): Position | undefined {
  if (!position.beat && position.step !== 4 && position.step !== 6) {
    return { ...position, beat: 1 };
  }
  const step = stepBy(position.step, 1);
  return step && { step };
}

export const tourCopy: Record<Step, [string, string, string?]> = {
  1: [
    "Pause a risky delivery",
    "Layla asks for her usual order. Open Why? to trace the paused delivery.",
    "One call put four dependent beliefs out of date. Delivery D-1042 stays paused.",
  ],
  2: [
    "Trace the loyalty echo",
    "Five Gold mentions share one independent root. Verify with the loyalty system.",
    "The loyalty system confirms Silver. The old Gold claim is superseded.",
  ],
  3: [
    "Forget with a receipt",
    "Layla asks to erase a health detail and restrict its use for recommendations. Confirm the preview to see the receipt.",
    "Check the signature and the leak probes on the signed receipt.",
  ],
  4: [
    "Inspect and restrict memory",
    "Open Restrict on Delivery address to see which purposes may use it.",
  ],
  5: [
    "Rewind the ledger",
    "On November 20, Riyadh was known and no beliefs were stale. Move forward to November 22.",
    "By November 22, the move put four dependent beliefs out of date.",
  ],
  6: [
    "See the evaluation",
    "Compare the policies and look at the cases where Second Thought still breaks.",
  ],
};
