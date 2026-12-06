import type { components } from "@/shared/api/schema";

type Graph = components["schemas"]["GraphResponse"];

export function memoryProvenance(graph: Graph) {
  const events = graph.timeline.filter(
    (event) => event.subject === graph.subject && event.status === "recorded",
  );
  const eventIds = new Set(events.map(({ id }) => id));
  const nodes = graph.nodes.map(({ data }) => data);
  const revoked = new Set(
    nodes.flatMap(({ belief }) =>
      belief?.state === "REVOKED" ? [belief.attribute] : [],
    ),
  );
  const entity: Record<string, unknown> = {};
  const entityIds = new Map<string, string>();
  const activity: Record<string, unknown> = {};
  const agent: Record<string, unknown> = {};
  const wasAssociatedWith: Record<string, unknown> = {};
  const wasGeneratedBy: Record<string, unknown> = {};
  const wasInformedBy: Record<string, unknown> = {};
  const wasDerivedFrom: Record<string, unknown> = {};

  for (const event of events) {
    const eventId = `st:event-${event.id}`;
    const sourceId = `st:source-${encodeURIComponent(JSON.stringify([event.channel, event.who]))}`;
    activity[eventId] = {
      "prov:startTime": event.observed_at,
      "st:event": event,
    };
    agent[sourceId] = { "prov:label": event.who, "st:channel": event.channel };
    wasAssociatedWith[`_:source-${event.id}`] = {
      "prov:activity": eventId,
      "prov:agent": sourceId,
    };
    for (const parent of event.derived_from ?? []) {
      if (eventIds.has(parent)) {
        wasInformedBy[`_:event-${event.id}-${parent}`] = {
          "prov:informed": eventId,
          "prov:informant": `st:event-${parent}`,
        };
      }
    }
  }

  for (const node of nodes) {
    const { claim, belief } = node;
    const memory = claim ?? belief;
    if (
      !memory ||
      memory.subject !== graph.subject ||
      revoked.has(memory.attribute)
    )
      continue;
    if (claim && !eventIds.has(claim.event_id)) continue;

    const id = `st:${node.type}-${node.id}`;
    entityIds.set(node.id, id);
    entity[id] = {
      "prov:label": memory.attribute,
      "prov:type": node.type,
      "st:record": memory,
    };
    if (claim) {
      wasGeneratedBy[`_:claim-${node.id}`] = {
        "prov:entity": id,
        "prov:activity": `st:event-${claim.event_id}`,
      };
    }
  }

  for (const { data: edge } of graph.edges) {
    // Claim derivation edges point from the derived claim to its premise.
    const [input, output] =
      edge.type === "derived_from"
        ? [edge.target, edge.source]
        : [edge.source, edge.target];
    const source = entityIds.get(input);
    const target = entityIds.get(output);
    if (
      source &&
      target &&
      ["supports", "depends_on", "derived_from"].includes(edge.type)
    ) {
      wasDerivedFrom[`_:derivation-${edge.id}`] = {
        "prov:generatedEntity": target,
        "prov:usedEntity": source,
      };
    }
  }

  return {
    prefix: { st: "urn:second-thought:memory:" },
    entity,
    activity,
    agent,
    wasDerivedFrom,
    wasGeneratedBy,
    wasAssociatedWith,
    wasInformedBy,
  };
}
