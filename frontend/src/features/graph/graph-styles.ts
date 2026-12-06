import type { Css, StylesheetJson } from "cytoscape";
import type { components } from "@/shared/api/schema";
import type { CanvasColor, CanvasPalette } from "@/shared/lib/canvas-theme";
import { nodeTypes } from "./graph-model";

type Schema = components["schemas"];

export const nodeShapes = {
  event: "rectangle",
  claim: "cut-rectangle",
  belief: "hexagon",
  action: "diamond",
} as const;

const beliefStyles = {
  KNOWN: {
    line: "solid",
    border: "verified",
    fill: "verified",
    text: "ground",
  },
  LIKELY: {
    line: "solid",
    border: "verified",
    fill: "ground",
    text: "verified",
  },
  UNSURE: { line: "dashed", border: "doubt", fill: "ground", text: "doubt" },
  CONTESTED: { line: "solid", border: "doubt", fill: "doubt", text: "ground" },
  STALE: { line: "dashed", border: "muted", fill: "panel", text: "muted" },
  SUPERSEDED: { line: "solid", border: "muted", fill: "offset", text: "muted" },
  REVOKED: { line: "solid", border: "ink", fill: "ink", text: "ground" },
} as const satisfies Record<
  Schema["BeliefState"],
  {
    line: Css.Node["border-style"];
    border: CanvasColor;
    fill: CanvasColor;
    text: CanvasColor;
  }
>;

export const edgeStyles = {
  supports: {
    line: "solid",
    arrow: "triangle",
    color: "muted",
    label: "Supports",
  },
  derived_from: {
    line: "dotted",
    arrow: "diamond",
    color: "ink",
    label: "Derived from",
  },
  depends_on: {
    line: "dashed",
    arrow: "triangle",
    color: "verified",
    label: "Depends on",
  },
  contradicts: {
    line: "dashed",
    arrow: "tee",
    color: "doubt",
    label: "Contradicts / invalidates",
  },
  used_by: {
    line: "solid",
    arrow: "chevron",
    color: "muted",
    label: "Used by",
  },
} as const satisfies Record<
  Schema["GraphEdgeType"],
  {
    line: Css.Edge["line-style"];
    arrow: Css.Edge["target-arrow-shape"];
    color: CanvasColor;
    label: string;
  }
>;

export function graphStyles(palette: CanvasPalette): StylesheetJson {
  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "font-family": palette.mono,
        "font-size": 12,
        "font-weight": 600,
        "line-height": 1.15,
        "text-valign": "center",
        "text-halign": "center",
        "text-wrap": "wrap",
        "background-color": palette.ground,
        "border-color": palette.hatch,
        "border-width": 1.5,
        color: palette.ink,
        height: 45,
      },
    },
    ...nodeTypes.map((type, index) => ({
      selector: `node.${type}`,
      style: { shape: nodeShapes[type], width: [99, 164, 210, 146][index] },
    })),
    {
      selector: "node.claim",
      style: { "background-color": palette.panel, "font-size": 11 },
    },
    {
      selector: "node.action",
      style: {
        height: 58,
        "border-color": palette.verified,
        color: palette.verified,
      },
    },
    {
      selector: "node.action.state-HELD",
      style: {
        "border-style": "dashed",
        "border-color": palette.doubt,
        color: palette.doubt,
      },
    },
    {
      selector: "node.action.state-PAUSED",
      style: {
        "background-color": palette.doubt,
        "border-color": palette.doubt,
        color: palette.ground,
      },
    },
    {
      selector: "node.action.state-EXECUTED",
      style: {
        "background-color": palette.muted,
        "border-color": palette.muted,
        color: palette.ground,
      },
    },
    {
      selector: "node.action.state-CANCELLED",
      style: {
        "background-color": palette.offset,
        "border-color": palette.muted,
        color: palette.muted,
      },
    },
    {
      selector: "node.event.state-shredded",
      style: {
        "background-color": palette.ink,
        "border-color": palette.ink,
        color: palette.ground,
      },
    },
    ...Object.entries(beliefStyles).map(([state, style]) => ({
      selector: `node.belief.state-${state}`,
      style: {
        "background-color": palette[style.fill],
        "border-style": style.line,
        "border-width": 2,
        "border-color": palette[style.border],
        color: palette[style.text],
      },
    })),
    {
      selector: "edge",
      style: { "curve-style": "bezier", width: 1.5, opacity: 0.75 },
    },
    ...Object.entries(edgeStyles).map(([type, style]) => ({
      selector: `edge.${type}`,
      style: {
        "line-style": style.line,
        "line-color": palette[style.color],
        "target-arrow-shape": style.arrow,
        "target-arrow-color": palette[style.color],
      },
    })),
    {
      selector: "node.highlighted",
      style: {
        "outline-color": palette.doubt,
        "outline-offset": 2,
        "outline-width": 2,
        "z-index": 1,
      },
    },
    {
      selector: "node.focused",
      style: {
        "outline-color": palette.ink,
        "outline-offset": 3,
        "outline-width": 3,
        "z-index": 2,
      },
    },
    { selector: "edge.highlighted", style: { opacity: 1, width: 2.5 } },
    { selector: "edge.dimmed", style: { opacity: 0.35 } },
  ];
}
