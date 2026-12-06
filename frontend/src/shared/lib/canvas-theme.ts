const colors = [
  "ground",
  "panel",
  "offset",
  "rule",
  "rule-strong",
  "ink",
  "muted",
  "doubt",
  "verified",
  "verified-tint",
  "highlighter",
  "hatch",
] as const;

export type CanvasColor = (typeof colors)[number];
export type CanvasPalette = Record<CanvasColor, string> & { mono: string };

export function canvasPalette(element: Element): CanvasPalette {
  const computed = getComputedStyle(element);
  const palette = Object.fromEntries(
    colors.map((color) => [
      color,
      computed.getPropertyValue(`--color-${color}`).trim(),
    ]),
  ) as Record<CanvasColor, string>;
  return { ...palette, mono: computed.getPropertyValue("--font-mono").trim() };
}
