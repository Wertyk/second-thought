import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { canvasPalette } from "@/shared/lib/canvas-theme";
import { layoutWidth } from "./graph-model";
import { graphStyles } from "./graph-styles";

type Highlight = { nodes: ReadonlySet<string>; links: ReadonlySet<string> };

function resetViewport(cy: Core) {
  cy.viewport({
    zoom: Math.min(1, Math.max(0.75, (cy.width() - 24) / layoutWidth)),
    pan: { x: 12, y: 8 },
  });
}

function revealNode(cy: Core, selected?: string) {
  if (!selected) return;
  const focused = cy.getElementById(selected);
  if (focused.empty()) return;
  const bounds = focused.renderedBoundingBox();
  if (
    bounds.x1 < 0 ||
    bounds.x2 > cy.width() ||
    bounds.y1 < 0 ||
    bounds.y2 > cy.height()
  ) {
    cy.center(focused);
  }
}

export function GraphCanvas({
  elements,
  selected,
  highlight,
  dim,
  onSelect,
  fit,
}: {
  elements: ElementDefinition[];
  selected?: string;
  highlight: Highlight;
  dim: boolean;
  onSelect: (id: string) => void;
  fit: boolean;
}) {
  const container = useRef<HTMLDivElement>(null);
  const instance = useRef<Core | null>(null);
  const [tooltip, setTooltip] = useState<{ id: string; label: string }>();

  const applyHighlight = useEffectEvent((cy: Core) => {
    cy.batch(() => {
      cy.elements().forEach((element) => {
        const node = element.isNode();
        const active = (node ? highlight.nodes : highlight.links).has(
          element.id(),
        );
        element.toggleClass("highlighted", active);
        element.toggleClass("dimmed", dim && !active);
        element.toggleClass("focused", node && element.id() === selected);
      });
    });
  });

  const resizeAndFit = useEffectEvent((cy: Core) => {
    cy.resize();
    if (fit) cy.fit(undefined, 20);
    else {
      resetViewport(cy);
      revealNode(cy, selected);
    }
  });

  useEffect(() => {
    const host = container.current;
    if (!host) return;
    let cy: Core | undefined;
    const observer = new ResizeObserver(() => {
      if (host.clientWidth === 0 || host.clientHeight === 0) return;
      if (!cy) {
        cy = cytoscape({
          container: host,
          elements,
          style: graphStyles(canvasPalette(host)),
          layout: { name: "preset", fit: false },
          autoungrabify: true,
          autounselectify: true,
          minZoom: 0.1,
          maxZoom: 2,
          boxSelectionEnabled: false,
        });
        instance.current = cy;
        cy.on("tap", "node", (event) => onSelect(event.target.id()));
        cy.on("mouseover", "node", (event) => {
          setTooltip({
            id: event.target.id(),
            label: event.target.data("fullLabel"),
          });
        });
        cy.on("mouseout", "node", () => setTooltip(undefined));
        cy.on("viewport", () => setTooltip(undefined));
        applyHighlight(cy);
      }
      resizeAndFit(cy);
    });
    observer.observe(host);
    return () => {
      observer.disconnect();
      instance.current = null;
      cy?.destroy();
    };
  }, [elements, onSelect]);

  useEffect(() => {
    if (instance.current) resizeAndFit(instance.current);
  }, [fit]);

  useEffect(() => {
    const cy = instance.current;
    if (!cy) return;
    applyHighlight(cy);
    if (!fit) revealNode(cy, selected);
  }, [dim, fit, highlight, selected]);

  return (
    <div className="case-graph-drawing relative grid min-h-72 flex-1 grid-rows-[minmax(0,1fr)] overflow-hidden bg-panel">
      {/* Cytoscape adds position: relative to the mount, so keep it in the grid row. */}
      <div
        ref={container}
        aria-hidden="true"
        className="relative h-full min-w-0 cursor-grab active:cursor-grabbing"
      />
      {tooltip && elements.some(({ data }) => data.id === tooltip.id) && (
        <div
          role="tooltip"
          className="pointer-events-none absolute inset-x-3 bottom-3 z-10 w-fit max-w-[calc(100%-1.5rem)] bg-ink px-2.5 py-1.5 text-sm wrap-break-word text-ground"
        >
          {tooltip.label}
        </div>
      )}
    </div>
  );
}
