import { type RefObject, useLayoutEffect } from "react";
import type { Segment } from "./timeline";
import type { Position, Step } from "./tour-state";

const focusByStep: Record<Step, { first: string[]; after?: string[] }> = {
  1: {
    first: ["chat-reply", "receipt-state", "chat-action"],
    after: ["graph"],
  },
  2: {
    first: ["chat-reply", "loyalty", "receipt-decision", "chat-action"],
    after: ["chat-reply", "loyalty"],
  },
  3: {
    first: ["chat-reply", "forget-preview"],
    after: ["forget-signature", "forget-counts"],
  },
  4: { first: ["inspector-header", "inspector-section", "inspector-sidebar"] },
  5: { first: ["graph"] },
  6: { first: ["evaluation-header", "evaluation-tabs"] },
};

export function usePresenterFraming(
  contentRef: RefObject<HTMLDivElement | null>,
  captionsRef: RefObject<HTMLElement | null>,
  enabled: boolean,
  position: Position | undefined,
  phase: Segment["requires"],
  pathname: string,
) {
  const step = position?.step;
  const beat = position?.beat;

  useLayoutEffect(() => {
    const content = contentRef.current;
    const captions = captionsRef.current;
    if (!enabled || !content || !captions) return;

    const focus = step ? focusByStep[step] : undefined;
    const keys =
      step === 3 && beat && phase === "probes"
        ? ["forget-probes"]
        : ((beat ? (focus?.after ?? focus?.first) : focus?.first) ?? []);
    const selector = keys
      .map((key) => `[data-presenter-focus="${key}"]`)
      .join(",");
    let frame = 0;
    function schedule() {
      if (!frame) frame = requestAnimationFrame(reframe);
    }

    const layout = new ResizeObserver(schedule);
    function reframe() {
      frame = 0;
      if (!content || !captions) return;
      const reserve = `${captions.getBoundingClientRect().height}px`;
      if (content.style.getPropertyValue("--tour-reserved-space") !== reserve) {
        content.style.setProperty("--tour-reserved-space", reserve);
      }

      const targets = selector
        ? [...content.querySelectorAll<HTMLElement>(selector)]
        : [];
      const boxes = targets.flatMap((target) => {
        layout.observe(target);
        return target.getClientRects().length
          ? [target.getBoundingClientRect()]
          : [];
      });
      const gap = 10;
      const captionTop = captions.getBoundingClientRect().top;
      // Use the smallest scroll offset that clears the captions. On small screens
      // where the group is taller than the viewport, keep its start on screen.
      const offset = boxes.length
        ? Math.max(
            0,
            Math.min(
              ...boxes.map(({ top }) => window.scrollY + top - gap),
              Math.max(...boxes.map(({ bottom }) => window.scrollY + bottom)) -
                captionTop +
                gap,
            ),
          )
        : 0;
      if (Math.abs(window.scrollY - offset) > 1)
        window.scrollTo({ top: offset, behavior: "instant" });
    }

    layout.observe(captions);
    layout.observe(content);
    const updates = new MutationObserver(schedule);
    updates.observe(content, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    window.addEventListener("resize", schedule);
    reframe();
    return () => {
      cancelAnimationFrame(frame);
      updates.disconnect();
      layout.disconnect();
      window.removeEventListener("resize", schedule);
      content.style.removeProperty("--tour-reserved-space");
    };
  }, [beat, captionsRef, contentRef, enabled, pathname, phase, step]);
}
