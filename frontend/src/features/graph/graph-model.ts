import type { ElementDefinition, Position } from "cytoscape";
import type { components } from "@/shared/api/schema";
import { label, valueLabel } from "@/shared/lib/format";

type Schema = components["schemas"];
export type Graph = Schema["GraphResponse"];
export type GraphNode = Schema["GraphNodeData"];
type GraphEdge = Schema["GraphEdgeData"];

export const nodeTypes = ["event", "claim", "belief", "action"] as const;

export function nodeName(node: GraphNode) {
  const name = label(node.label);
  if (node.belief)
    return `${name} · ${valueLabel(node.belief.value, node.belief.attribute)} · ${node.state}`;
  if (node.claim)
    return `${name} · ${valueLabel(node.claim.value, node.claim.attribute)}`;
  return `${node.id} · ${name} · ${label(node.state)}`;
}

function truncate(value: string, limit: number) {
  const characters = [...value.replaceAll(/\s+/g, " ")];
  return characters.length <= limit
    ? characters.join("")
    : `${characters.slice(0, limit - 1).join("")}…`;
}

function canvasLabel(node: GraphNode) {
  const title = truncate(label(node.label), 23);
  if (node.belief) {
    const value = truncate(
      valueLabel(node.belief.value, node.belief.attribute),
      16,
    );
    const display =
      node.state === "SUPERSEDED"
        ? [...value].map((character) => `${character}\u0336`).join("")
        : value;
    return `${title}\n${node.state} · ${display}`;
  }
  if (node.state === "shredded") return `${truncate(node.id, 13)}\nERASED`;
  if (node.claim)
    return `${title}\n${truncate(valueLabel(node.claim.value, node.claim.attribute), 20)}`;
  if (node.action) return `${truncate(node.id, 13)}\n${node.state}`;
  return `${truncate(node.id, 13)}\n${title}`;
}

export function beliefMatches(node: GraphNode, beliefs: readonly string[]) {
  return (
    node.type === "belief" &&
    beliefs.some((belief) => belief === node.id || belief === node.attribute)
  );
}

export function receiptCauseEvents(receipt: Schema["RelianceReceipt"]) {
  return new Set(
    receipt.relied_on.flatMap(({ state, flags }) =>
      state === "STALE"
        ? flags.flatMap(({ event_id }) => (event_id ? [event_id] : []))
        : [],
    ),
  );
}

export function graphNodes(graph: Graph, beliefs: readonly string[]) {
  const stale = new Set(
    graph.nodes
      .filter(({ data }) => data.state === "STALE")
      .map(({ data }) => data.id),
  );
  const causes = new Set(
    graph.edges
      .filter(
        ({ data }) => data.type === "depends_on" && stale.has(data.target),
      )
      .map(({ data }) => data.source),
  );
  function priority(node: GraphNode) {
    if (beliefMatches(node, beliefs)) return 0;
    if (
      node.state === "STALE" ||
      causes.has(node.id) ||
      causes.has(node.claim?.event_id ?? "")
    )
      return 1;
    return 2;
  }
  return graph.nodes
    .map(({ data }) => data)
    .sort(
      (a, b) =>
        nodeTypes.indexOf(a.type) - nodeTypes.indexOf(b.type) ||
        priority(a) - priority(b) ||
        (a.claim?.event_id ?? a.label).localeCompare(
          b.claim?.event_id ?? b.label,
          "en",
        ) ||
        a.id.localeCompare(b.id, "en"),
    );
}

export function graphEdges(graph: Graph) {
  const nodes = new Map(graph.nodes.map(({ data }) => [data.id, data]));
  return graph.edges.flatMap(({ data }) => {
    const source = nodes.get(data.source);
    const target = nodes.get(data.target);
    if (!source || !target) return [];
    // The real graph points from a derived claim to its premise. Event
    // derivation can point either way, so read the parent IDs from the event.
    const reverse =
      data.type === "derived_from" &&
      (source.type === "claim" ||
        source.event?.derived_from?.includes(target.id));
    return [reverse ? { ...data, source: target.id, target: source.id } : data];
  });
}

export const layoutWidth = 820;
const laneX = { event: 81, claim: 260, belief: 488, action: 725 };

export function graphElements(
  nodes: readonly GraphNode[],
  edges: readonly GraphEdge[],
): ElementDefinition[] {
  const rows = { event: 0, claim: 0, belief: 0, action: 0 };
  return [
    ...nodes.map((node): ElementDefinition => {
      const row = rows[node.type]++;
      const position: Position = { x: laneX[node.type], y: 36 + 62 * row };
      return {
        group: "nodes",
        data: {
          id: node.id,
          label: canvasLabel(node),
          fullLabel: nodeName(node),
        },
        classes: [node.type, `state-${node.state}`],
        position,
      };
    }),
    ...edges.map(
      (edge): ElementDefinition => ({
        group: "edges",
        data: edge,
        classes: [edge.type],
      }),
    ),
  ];
}

export function blastRadius(
  edges: readonly GraphEdge[],
  seeds: readonly string[],
) {
  const downstream = new Map<string, GraphEdge[]>();
  for (const edge of edges) {
    if (edge.type === "contradicts") continue;
    const outgoing = downstream.get(edge.source);
    if (outgoing) outgoing.push(edge);
    else downstream.set(edge.source, [edge]);
  }

  const nodes = new Set(seeds);
  const links = new Set<string>();
  const queue = [...nodes];
  for (const node of queue) {
    for (const edge of downstream.get(node) ?? []) {
      links.add(edge.id);
      if (nodes.has(edge.target)) continue;
      nodes.add(edge.target);
      queue.push(edge.target);
    }
  }
  return { nodes, links };
}
