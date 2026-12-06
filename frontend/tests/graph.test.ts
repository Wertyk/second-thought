import { readFileSync } from "node:fs";
import cytoscape from "cytoscape";
import { expect, test } from "vitest";
import {
  beliefMatches,
  blastRadius,
  type Graph,
  type GraphNode,
  graphEdges,
  graphElements,
  graphNodes,
  receiptCauseEvents,
} from "@/features/graph/graph-model";
import { graphStyles } from "@/features/graph/graph-styles";
import type { components } from "@/shared/api/schema";
import type { CanvasPalette } from "@/shared/lib/canvas-theme";
import { beliefAppearance } from "@/shared/lib/state-styles";

type Schema = components["schemas"];
type EdgeType = Schema["GraphEdgeType"];
const now = "2026-12-06T09:00:00+03:00";
const states = Object.keys(beliefAppearance) as Schema["BeliefState"][];
const longValue = "Riyadh, King Fahd Road, Synthetic Building 42";
const beliefNodes: GraphNode[] = states.map((state) => ({
  id: state,
  type: "belief",
  label: "delivery_address",
  attribute: "delivery_address",
  state,
  belief: {
    id: state,
    subject: "C-test",
    attribute: "delivery_address",
    state,
    value: longValue,
    category: "Address",
    purposes: [],
    purpose_ok: true,
    b: 0.6,
    u: 0.3,
    d: 0.1,
    a: 0.5,
    p: 0.75,
    mentions: 2,
    independent_roots: 1,
    roots: [],
    flags: [],
    freshness: { age_days: 1, half_life_days: 60 },
    would_change_my_mind: [],
  },
}));

function event(id: string, derived_from: string[] = []): GraphNode {
  return {
    id,
    type: "event",
    label: "voice",
    state: "recorded",
    event: {
      id,
      derived_from,
      subject: "C-test",
      status: "recorded",
      channel: "voice",
      who: "customer",
      verified: true,
      observed_at: now,
      recorded_at: now,
      purposes: [],
    },
  };
}

function edge(id: string, source: string, target: string, type: EdgeType) {
  return { data: { id, source, target, type } };
}

const realDerivation = edge("event-derivation", "E2", "E1", "derived_from");

const fixture: Graph = {
  subject: "C-test",
  valid_at: now,
  tx_at: now,
  timeline: [],
  nodes: (
    [
      event("E1"),
      event("E2", ["E1"]),
      { id: "C1", type: "claim", label: "delivery_address", state: "stated" },
      { id: "C2", type: "claim", label: "delivery_address", state: "inferred" },
      ...beliefNodes,
      { id: "D1", type: "action", label: "reorder", state: "PAUSED" },
    ] satisfies GraphNode[]
  ).map((data) => ({ data })),
  edges: [
    realDerivation,
    edge("supports", "E2", "C1", "supports"),
    edge("claim-derivation", "C2", "C1", "derived_from"),
    edge("depends", "C2", "STALE", "depends_on"),
    edge("used", "STALE", "D1", "used_by"),
    edge("contradicts", "C1", "UNSURE", "contradicts"),
    edge("cycle", "D1", "E1", "depends_on"),
    edge("dangling", "E1", "absent", "supports"),
  ],
};

test("renders deterministic layers, readable belief states, and distinct relationship styles", () => {
  const edges = graphEdges(fixture);
  const nodes = graphNodes(fixture, []);
  const elements = graphElements(nodes, edges);
  expect(
    graphElements(
      graphNodes({ ...fixture, nodes: [...fixture.nodes].reverse() }, []),
      edges,
    ),
  ).toEqual(elements);

  const stylesheet = readFileSync(
    new URL("../src/app/styles.css", import.meta.url),
    "utf8",
  );
  const colors = Object.fromEntries(
    [...stylesheet.matchAll(/--color-([a-z-]+): (#[a-f0-9]+);/g)].map(
      ([, token, value]) => [token, value],
    ),
  );
  const palette = {
    ...colors,
    mono: /--font-mono: ([^;]+);/.exec(stylesheet)?.[1],
  } as CanvasPalette;
  const cy = cytoscape({
    headless: true,
    styleEnabled: true,
    elements,
    style: graphStyles(palette),
    layout: { name: "preset" },
  });
  try {
    const examples = ["E1", "C1", "KNOWN", "D1"].map((id) =>
      cy.getElementById(id),
    );
    expect(examples.map((node) => node.style("shape"))).toEqual([
      "rectangle",
      "cut-rectangle",
      "hexagon",
      "diamond",
    ]);
    const columns = examples.map((node) => node.position("x"));
    expect(columns).toEqual([...columns].sort((a, b) => a - b));
    expect(new Set(columns).size).toBe(4);

    for (const state of states) {
      const rendered = cy.getElementById(state);
      const border = rendered.style("border-style");
      expect(beliefAppearance[state].styles.split(" ")).toContain(
        `border-${border}`,
      );
      expect(rendered.style("label")).toContain(state);
      expect(rendered.style("label")).toContain("…");
      expect(rendered.data("fullLabel")).toContain(longValue);
    }
    expect(
      new Set(
        states.map((state) =>
          ["background-color", "border-color", "border-style", "color"]
            .map((property) => cy.getElementById(state).style(property))
            .join("/"),
        ),
      ).size,
    ).toBe(states.length);

    const appearance = [
      "supports",
      "claim-derivation",
      "depends",
      "contradicts",
      "used",
    ].map((id) => {
      const rendered = cy.getElementById(id);
      return [
        rendered.style("line-style"),
        rendered.style("target-arrow-shape"),
      ];
    });
    expect(appearance).toEqual([
      ["solid", "triangle"],
      ["dotted", "diamond"],
      ["dashed", "triangle"],
      ["dashed", "tee"],
      ["solid", "chevron"],
    ]);
  } finally {
    cy.destroy();
  }
});

test("resolves Why links by belief ID or attribute and follows all downstream edge types", () => {
  const believed = graphNodes(fixture, ["STALE", "delivery_address"]).filter(
    (node) => beliefMatches(node, ["STALE", "delivery_address"]),
  );
  expect(believed).toHaveLength(states.length);
  expect(
    graphNodes(fixture, ["STALE"]).filter((node) =>
      beliefMatches(node, ["STALE"]),
    ),
  ).toMatchObject([{ id: "STALE" }]);

  for (const eventDerivation of [
    realDerivation,
    edge("event-derivation", "E1", "E2", "derived_from"),
  ]) {
    const edges = graphEdges({
      ...fixture,
      edges: [eventDerivation, ...fixture.edges.slice(1)],
    });
    const radius = blastRadius(edges, ["E1"]);
    expect(radius.nodes).toEqual(
      new Set(["E1", "E2", "C1", "C2", "STALE", "D1"]),
    );
    expect([...radius.links]).toEqual([
      "event-derivation",
      "supports",
      "claim-derivation",
      "depends",
      "used",
      "cycle",
    ]);
    expect(blastRadius(edges, ["STALE", "UNSURE"]).nodes).toEqual(
      new Set(["STALE", "UNSURE", "D1", "E1", "E2", "C1", "C2"]),
    );
  }
});

test("links a stale receipt to its causal event even when some dependent beliefs were omitted", () => {
  const stale = beliefNodes.find(({ state }) => state === "STALE")?.belief;
  if (!stale) throw new Error("Missing stale belief");
  const decision = {
    kind: "ASK",
    reason_code: "needs_confirmation",
    action: null,
  } as const;
  const events = receiptCauseEvents({
    type: "reliance",
    id: "synthetic-turn",
    decision,
    relied_on: [
      {
        ...stale,
        flags: [{ code: "invalidation", reason: "Moved", event_id: "E1" }],
      },
    ],
    premise_checks: [],
    branches: [],
    verification: { chosen: null, cost: null, rejected: [] },
    outcome_invariant: false,
    excluded: { revoked: 0, restricted: 0 },
    llm: [],
  });
  expect(events).toEqual(new Set(["E1"]));
  const edges = graphEdges({
    ...fixture,
    edges: [...fixture.edges, edge("sibling", "E1", "LIKELY", "depends_on")],
  });
  const highlighted = blastRadius(edges, [...events]);
  expect(highlighted.nodes).toEqual(
    new Set(["E1", "E2", "C1", "C2", "STALE", "LIKELY", "D1"]),
  );
});
