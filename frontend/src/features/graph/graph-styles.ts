import type { Css, StylesheetJson } from "cytoscape";
import type { components } from "@/shared/api/schema";
import { nodeTypes } from "./graph-model";

type Schema = components["schemas"];

export const nodeShapes = {
  event: "round-rectangle",
  claim: "ellipse",
  belief: "round-hexagon",
  action: "round-diamond",
} as const;

export const beliefStyles = {
  KNOWN: { line: "solid", border: "#10b981", fill: "#ecfdf5", text: "#064e3b" },
  LIKELY: {
    line: "double",
    border: "#14b8a6",
    fill: "#f0fdfa",
    text: "#134e4a",
  },
  UNSURE: {
    line: "dotted",
    border: "#78716c",
    fill: "#fafaf9",
    text: "#292524",
  },
  CONTESTED: {
    line: "dashed",
    border: "#f97316",
    fill: "#fff7ed",
    text: "#7c2d12",
  },
  STALE: {
    line: "dashed",
    border: "#d97706",
    fill: "#fffbeb",
    text: "#78350f",
  },
  SUPERSEDED: {
    line: "double",
    border: "#78716c",
    fill: "#f5f5f4",
    text: "#292524",
  },
  REVOKED: {
    line: "solid",
    border: "#1c1917",
    fill: "#1c1917",
    text: "#ffffff",
  },
} as const satisfies Record<
  Schema["BeliefState"],
  { line: Css.Node["border-style"]; border: string; fill: string; text: string }
>;

export const edgeStyles = {
  supports: {
    line: "solid",
    arrow: "triangle",
    color: "#57534e",
    label: "Supports",
  },
  derived_from: {
    line: "dotted",
    arrow: "diamond",
    color: "#0f766e",
    label: "Derived from",
  },
  depends_on: {
    line: "dashed",
    arrow: "triangle",
    color: "#1d4ed8",
    label: "Depends on",
  },
  contradicts: {
    line: "dashed",
    arrow: "tee",
    color: "#b91c1c",
    label: "Contradicts",
  },
  used_by: {
    line: "solid",
    arrow: "chevron",
    color: "#7e22ce",
    label: "Used by",
  },
} as const satisfies Record<
  Schema["GraphEdgeType"],
  {
    line: Css.Edge["line-style"];
    arrow: Css.Edge["target-arrow-shape"];
    color: string;
    label: string;
  }
>;

export const graphStyles: StylesheetJson = [
  {
    selector: "node",
    style: {
      label: "data(label)",
      "font-family": "system-ui, sans-serif",
      "font-size": 13,
      "font-weight": 600,
      "line-height": 1.15,
      "text-valign": "center",
      "text-halign": "center",
      "text-wrap": "wrap",
      "background-color": "#ffffff",
      "border-color": "#a8a29e",
      "border-width": 1.5,
      color: "#292524",
      height: 45,
    },
  },
  ...nodeTypes.map((type, index) => ({
    selector: `node.${type}`,
    style: {
      shape: nodeShapes[type],
      width: [99, 164, 210, 146][index],
    },
  })),
  { selector: "node.claim", style: { "font-size": 12 } },
  {
    selector: "node.action",
    style: {
      height: 58,
      "background-color": "#faf5ff",
      "border-color": "#a855f7",
    },
  },
  {
    selector: "node.action.state-PAUSED",
    style: {
      "background-color": "#fffbeb",
      "border-color": "#d97706",
      "border-style": "dashed",
    },
  },
  ...Object.entries(beliefStyles).map(([state, style]) => ({
    selector: `node.belief.state-${state}`,
    style: {
      "background-color": style.fill,
      "border-style": style.line,
      "border-width": style.line === "double" ? 4 : 2,
      "border-color": style.border,
      color: style.text,
    },
  })),
  {
    selector: "edge",
    style: { "curve-style": "bezier", width: 1.5, opacity: 0.6 },
  },
  ...Object.entries(edgeStyles).map(([type, style]) => ({
    selector: `edge.${type}`,
    style: {
      "line-style": style.line,
      "line-color": style.color,
      "target-arrow-shape": style.arrow,
      "target-arrow-color": style.color,
    },
  })),
  {
    selector: "node.highlighted",
    style: {
      "outline-color": "#115e59",
      "outline-offset": 2,
      "outline-width": 2,
      "z-index": 1,
    },
  },
  {
    selector: "node.focused",
    style: {
      "outline-color": "#134e4a",
      "outline-offset": 3,
      "outline-width": 3,
      "z-index": 2,
    },
  },
  { selector: "edge.highlighted", style: { opacity: 1, width: 2.5 } },
  { selector: ".dimmed", style: { opacity: 0.16 } },
];
