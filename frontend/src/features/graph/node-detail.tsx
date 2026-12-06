import { type ReactNode, useId } from "react";
import { BeliefState } from "@/entities/belief/belief-state";
import { OpinionBar } from "@/entities/belief/opinion-bar";
import type { components } from "@/shared/api/schema";
import { demoDateTime, label, valueLabel } from "@/shared/lib/format";
import type { GraphNode } from "./graph-model";

type Schema = components["schemas"];

function Fields({ entries }: { entries: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
      {entries.map(([key, value]) => (
        <div key={key} className="contents">
          <dt className="text-stone-600">{key}</dt>
          <dd className="wrap-break-word text-stone-900">{value ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

function DateTime({
  instant,
  clock,
}: {
  instant?: string | null;
  clock: string;
}) {
  if (!instant) return "—";
  return (
    <time dateTime={instant} title={instant}>
      {demoDateTime(instant, clock)}
    </time>
  );
}

export function BeliefOpinion({ belief }: { belief: Schema["Belief"] }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-semibold wrap-break-word">
          {valueLabel(belief.value, belief.attribute)}
        </p>
        <BeliefState state={belief.state} />
      </div>
      <OpinionBar {...belief} />
      <p className="text-xs font-medium text-stone-700">
        {belief.mentions} {belief.mentions === 1 ? "mention" : "mentions"} ·{" "}
        {belief.independent_roots} independent{" "}
        {belief.independent_roots === 1 ? "root" : "roots"}
      </p>
    </div>
  );
}

export function NodeDetail({
  node,
  nodes,
  clock,
  onSelect,
}: {
  node: GraphNode;
  nodes: readonly GraphNode[];
  clock: string;
  onSelect: (id: string) => void;
}) {
  const headingId = useId();
  const { action, belief, claim } = node;
  const sourceId = claim?.event_id ?? action?.cause_event_id;
  const event = node.event ?? nodes.find(({ id }) => id === sourceId)?.event;
  const eventContent =
    event?.text ??
    (event?.fields && Object.keys(event.fields).length > 0
      ? valueLabel(event.fields)
      : null);
  const description = claim
    ? valueLabel(claim.value, claim.attribute)
    : (action?.reason ?? eventContent);
  const provenance = new Map<string, string | undefined | null>();
  for (const { claim: evidence } of nodes) {
    if (
      evidence &&
      (claim ? evidence.id === claim.id : evidence.event_id === event?.id)
    ) {
      provenance.set(evidence.root_id, evidence.root_kind);
    }
  }

  return (
    <section aria-labelledby={headingId} className="space-y-2.5">
      <div>
        <p className="text-xs font-medium text-stone-600">
          {label(node.type)}
          {(event && node.type === "event") || action ? ` · ${node.id}` : ""}
        </p>
        <h3 id={headingId} className="text-base font-semibold wrap-break-word">
          {label(node.label)}
        </h3>
      </div>
      {belief ? (
        <>
          <BeliefOpinion belief={belief} />
          {belief.flags.map(({ code, event_id, reason }) => (
            <p
              key={`${code}/${event_id}/${reason}`}
              className="text-xs text-stone-700"
            >
              {reason}{" "}
              {event_id && nodes.some(({ id }) => id === event_id) && (
                <button
                  type="button"
                  className="font-semibold text-teal-900 underline"
                  onClick={() => onSelect(event_id)}
                >
                  {event_id}
                </button>
              )}
            </p>
          ))}
          {belief.roots.length > 0 && (
            <ul aria-label="Independent roots" className="space-y-2.5">
              {belief.roots.map((root) => {
                const origin = nodes.find(
                  ({ id }) => id === root.event_id,
                )?.event;
                return (
                  <li
                    key={root.id}
                    className="space-y-1 border-t border-stone-200 pt-2"
                  >
                    {origin && (
                      <button
                        type="button"
                        className="text-xs font-semibold text-teal-900 underline"
                        onClick={() => onSelect(origin.id)}
                      >
                        Event {origin.id}
                      </button>
                    )}
                    <Fields
                      entries={[
                        ["Channel", label(root.channel)],
                        ["Speaker", root.who],
                        ["Verified", root.verified ? "Yes" : "No"],
                        [
                          "Valid time",
                          <DateTime instant={root.observed_at} clock={clock} />,
                        ],
                        [
                          "Recorded time",
                          <DateTime
                            instant={origin?.recorded_at}
                            clock={clock}
                          />,
                        ],
                        ["Root ID", root.id],
                        ["Root kind", label(root.kind)],
                      ]}
                    />
                  </li>
                );
              })}
            </ul>
          )}
        </>
      ) : (
        <>
          {description && (
            <p className="text-sm wrap-break-word">{description}</p>
          )}
          <Fields
            entries={[
              ["State", action?.state ?? label(node.state)],
              ["Channel", event && label(event.channel)],
              ["Speaker", event?.who],
              ["Verified", event && (event.verified ? "Yes" : "No")],
              [
                "Valid time",
                <DateTime
                  instant={claim?.valid_from ?? event?.observed_at}
                  clock={clock}
                />,
              ],
              [
                "Recorded time",
                <DateTime
                  instant={claim?.recorded_at ?? event?.recorded_at}
                  clock={clock}
                />,
              ],
              ...(action
                ? [
                    [
                      "Scheduled for",
                      <DateTime instant={action.scheduled_at} clock={clock} />,
                    ] satisfies [string, ReactNode],
                  ]
                : []),
            ]}
          />
          {provenance.size > 0 ? (
            <ul aria-label="Claim roots" className="space-y-2">
              {[...provenance].map(([id, kind]) => (
                <li key={id}>
                  <Fields
                    entries={[
                      ["Root ID", id],
                      ["Root kind", kind && label(kind)],
                    ]}
                  />
                </li>
              ))}
            </ul>
          ) : (
            <Fields
              entries={[
                ["Root ID", null],
                ["Root kind", null],
              ]}
            />
          )}
          {sourceId && event && (
            <button
              type="button"
              className="text-xs font-semibold text-teal-900 underline"
              onClick={() => onSelect(sourceId)}
            >
              Event {sourceId}
            </button>
          )}
        </>
      )}
    </section>
  );
}
