import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useRouter, useRouterState } from "@tanstack/react-router";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { type ChatTurn, whySearch } from "@/features/chat/chat-data";
import { verificationQuery } from "@/features/forget-receipt/receipt-data";
import { memoryKeys, receiptByIdQuery } from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import { resetDemo } from "@/shared/api/session";
import { usePresenterFraming } from "./presenter-framing";
import {
  type Frame,
  parseTimeline,
  presenterCaption,
  scheduleTimeline,
} from "./timeline";
import { TourContext } from "./tour-context";
import {
  cachedTourTurn,
  clearLegacyRun,
  clearRun,
  prepareTour,
  readRun,
} from "./tour-run";
import {
  clearTour,
  nextBeat,
  type Position,
  positionOrder,
  type Step,
  stepBy,
  type TourSearch,
  tourCopy,
  tourKeys,
} from "./tour-state";

const actionNames: Partial<Record<Step, string>> = {
  1: "Show the cascade",
  2: "Check loyalty",
  3: "Confirm forgetting and open receipt",
  5: "Go to Nov 22",
};

export function DemoTour({
  search,
  children,
}: {
  search: TourSearch;
  children: ReactNode;
}) {
  const { tour: step, beat, autoplay, tourRun, tourStarted } = search;
  const client = useQueryClient();
  const navigate = useNavigate();
  const router = useRouter();
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  });
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<{
    message: string;
    retry: () => void;
  }>();
  const [frame, setFrame] = useState<Frame>();
  const content = useRef<HTMLDivElement>(null);
  const captions = useRef<HTMLElement>(null);
  const running = useRef(false);
  const resumed = useRef<string>(undefined);
  const timeline = useQuery({
    queryKey: ["presenter-timeline"],
    queryFn: async ({ signal }) => {
      const response = await fetch("/video/timeline.json", { signal });
      if (!response.ok)
        throw new Error("Could not load the presenter timeline.");
      return parseTimeline(await response.json());
    },
    enabled: Boolean(autoplay),
    retry: false,
    staleTime: Infinity,
  });
  const meta = useQuery({ ...metaQuery, enabled: Boolean(step && tourRun) });
  const demoTurn = step && step <= 3 ? `T${step}` : "T1";
  const subject = meta.data?.suggestions?.find(
    ({ id }) => id === demoTurn,
  )?.subject;
  const previewTurn = useQuery<ChatTurn[]>({
    queryKey: memoryKeys.chatTurns(step === 3 ? (subject ?? "") : ""),
    queryFn: skipToken,
  });
  const forgetPreview =
    step === 3 && !beat
      ? (previewTurn.data?.at(-1)?.answers.second_thought?.forget_preview ??
        undefined)
      : undefined;
  const receiptId = pathname.startsWith("/receipts/")
    ? pathname.slice("/receipts/".length)
    : undefined;
  const showingReceipt = Boolean(
    autoplay &&
      step === 3 &&
      beat &&
      receiptId &&
      tourRun &&
      readRun(tourRun).forget?.receiptId === receiptId,
  );
  const receiptQuery = useQuery({
    ...receiptByIdQuery(showingReceipt ? (receiptId ?? "") : ""),
    enabled: showingReceipt,
  });
  const forgetReceipt =
    showingReceipt &&
    !receiptQuery.isError &&
    receiptQuery.data?.type === "forget"
      ? receiptQuery.data
      : undefined;
  const verification = useQuery(verificationQuery(forgetReceipt));

  useEffect(clearLegacyRun, []);

  const command = useCallback((operation: () => Promise<unknown>) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setFailure(undefined);
    void operation()
      .catch((error: unknown) =>
        setFailure({
          message:
            error instanceof Error
              ? error.message
              : "The tour could not continue.",
          retry: () => command(operation),
        }),
      )
      .finally(() => {
        running.current = false;
        setBusy(false);
      });
  }, []);

  const open = useCallback(
    async (position: Position, state: TourSearch & { tourRun: string }) => {
      const { subject, turn, receiptId } = await prepareTour(
        client,
        state.tourRun,
        position,
      );
      const { step, beat } = position;
      const search: TourSearch = {
        ...state,
        tour: step,
        beat,
        tourStarted: state.autoplay
          ? (state.tourStarted ?? Date.now())
          : undefined,
      };
      const replace = Boolean(state.autoplay);
      const customer = { customer: subject };
      if (step === 1 && beat) {
        const answer = turn?.answers.second_thought;
        if (!answer) throw new Error("The delivery receipt is unavailable.");
        await navigate({
          to: "/graph/$customer",
          params: customer,
          search: { ...search, ...whySearch(answer) },
          replace,
        });
      } else if (step === 3 && receiptId) {
        await navigate({
          to: "/receipts/$id",
          params: { id: receiptId },
          search: { ...search, beat: 1 },
          replace,
        });
      } else if (step <= 3) {
        await navigate({
          to: "/c/$customer",
          params: customer,
          search,
          replace,
        });
      } else if (step === 4) {
        await navigate({
          to: "/me/$customer",
          params: customer,
          search,
          replace,
        });
      } else if (step === 5) {
        await navigate({
          to: "/graph/$customer",
          params: customer,
          search: { ...search, beliefs: [], receipt: undefined },
          replace,
        });
      } else {
        await navigate({ to: "/eval", search, replace });
      }
    },
    [client, navigate],
  );

  const start = useCallback(
    (step: Step = 1, presenter?: 1) => {
      const tourRun = crypto.randomUUID();
      command(async () => {
        await resetDemo(client);
        clearRun();
        await open({ step }, { ...clearTour, autoplay: presenter, tourRun });
      });
    },
    [client, command, open],
  );

  const move = useCallback(
    (position: Position) => {
      if (tourRun) {
        command(() => open(position, { autoplay, tourRun, tourStarted }));
      }
    },
    [autoplay, command, open, tourRun, tourStarted],
  );

  const exit = useCallback(() => {
    const url = new URL(router.history.location.href, window.location.origin);
    for (const key of tourKeys) url.searchParams.delete(key);
    router.history.replace(url.pathname + url.search + url.hash);
    setFailure(undefined);
  }, [router]);

  useEffect(() => {
    if (autoplay && !tourStarted && !failure && !busy && timeline.data)
      start(1, 1);
    if (!autoplay && step && !tourRun && !failure && !busy) start(step);
  }, [
    autoplay,
    busy,
    failure,
    start,
    step,
    timeline.data,
    tourRun,
    tourStarted,
  ]);

  useEffect(() => {
    if (!timeline.data || !tourStarted || !autoplay) return;
    return scheduleTimeline(timeline.data, tourStarted, setFrame);
  }, [autoplay, timeline.data, tourStarted]);

  useEffect(() => {
    if (!autoplay || !tourStarted || !step || !frame || busy || failure) return;
    const current = { step, beat };
    if (positionOrder(current) < positionOrder(frame.segment)) {
      const next = nextBeat(current);
      if (next) move(next);
    } else if (frame.finished) {
      exit();
    }
  }, [autoplay, beat, busy, exit, failure, frame, move, step, tourStarted]);

  useEffect(() => {
    if (
      !tourRun ||
      (step !== 1 && step !== 2 && step !== 3) ||
      !pathname.startsWith("/c/")
    ) {
      resumed.current = undefined;
      return;
    }
    if (busy || failure || meta.isPending) return;
    const key = `${tourRun}:${pathname}:${step}`;
    if (resumed.current === key) return;
    resumed.current = key;
    const run = readRun(tourRun);
    if (step === 3) {
      if (!forgetPreview) move({ step });
    } else if (!subject || !cachedTourTurn(client, subject, run.turns[step])) {
      command(() => prepareTour(client, tourRun, { step }, true));
    }
  }, [
    busy,
    client,
    command,
    failure,
    forgetPreview,
    meta.isPending,
    move,
    pathname,
    step,
    subject,
    tourRun,
  ]);

  const prev = step && stepBy(step, -1);
  const next = step && stepBy(step, 1);
  const action = step && !beat ? actionNames[step] : undefined;
  const act = () => {
    if (action && step) move({ step, beat: 1 });
  };
  const error =
    failure?.message ?? (autoplay ? timeline.error?.message : undefined);
  const reset = () =>
    command(async () => {
      await resetDemo(client);
      clearRun();
      if (step) exit();
    });
  const active = Boolean(step && tourRun);
  const showBar = Boolean(step || autoplay);
  const caption = step && (tourCopy[step][beat ? 2 : 1] ?? tourCopy[step][1]);
  const narration = frame
    ? step === 3 &&
      positionOrder({ step, beat }) < positionOrder(frame.segment) &&
      !forgetReceipt
      ? "Preparing the forget receipt…"
      : presenterCaption(frame.segment, forgetReceipt, verification.data?.valid)
    : "Preparing the presenter tour…";

  usePresenterFraming(
    content,
    captions,
    Boolean(autoplay),
    step ? { step, beat } : undefined,
    frame?.segment.requires,
    pathname,
  );

  return (
    <TourContext.Provider
      value={{ search, busy, error, subject, forgetPreview, reset, start, act }}
    >
      <div
        data-tour-mode={autoplay ? "presenter" : active ? "guided" : undefined}
        ref={content}
        className={showBar ? "app-shell tour-content" : "app-shell"}
      >
        {children}
      </div>
      {showBar && (
        <aside
          ref={captions}
          aria-label={autoplay ? "Presenter captions" : "Guided tour"}
          className="tour-bar fixed inset-x-0 bottom-0 z-30 max-h-dvh overflow-y-auto border-t border-ink bg-ink text-ground"
        >
          <div className="case-shell py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
            {error ? (
              <div className="flex flex-wrap items-center gap-3">
                <p role="alert">{error}</p>
                <button
                  type="button"
                  className="tour-control"
                  onClick={failure?.retry ?? (() => void timeline.refetch())}
                >
                  Retry
                </button>
                <button type="button" className="tour-control" onClick={exit}>
                  Exit
                </button>
              </div>
            ) : autoplay ? (
              <p className="text-center text-base leading-snug font-semibold sm:text-2xl">
                {narration}
              </p>
            ) : (
              step && (
                <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
                  <div className="min-w-0 flex-1 basis-64" aria-live="polite">
                    <p className="eyebrow text-ground">
                      Step {step} of 6 <span aria-hidden="true">·</span>{" "}
                      {tourCopy[step][0]}
                    </p>
                    <p className="mt-0.5 text-sm">
                      {busy || !active ? "Updating the demo…" : caption}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      className="tour-control"
                      disabled={busy || !active || !prev}
                      onClick={() => prev && move({ step: prev })}
                    >
                      Back
                    </button>
                    {action && (
                      <button
                        type="button"
                        className="tour-control"
                        disabled={busy || !active}
                        onClick={act}
                      >
                        {action}
                      </button>
                    )}
                    <button
                      type="button"
                      className="tour-control bg-ground text-ink hover:bg-offset"
                      disabled={busy || !active || Boolean(action)}
                      onClick={() => (next ? move({ step: next }) : exit())}
                    >
                      {next ? "Next" : "Finish"}
                    </button>
                    <button
                      type="button"
                      className="tour-control"
                      disabled={busy}
                      onClick={exit}
                    >
                      Exit
                    </button>
                  </div>
                </div>
              )
            )}
          </div>
        </aside>
      )}
    </TourContext.Provider>
  );
}
