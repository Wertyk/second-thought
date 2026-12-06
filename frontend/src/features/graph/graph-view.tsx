import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowLeft, Expand, GitFork } from "lucide-react";
import { useCallback, useId, useMemo, useState } from "react";
import { BeliefState } from "@/entities/belief/belief-state";
import { receiptQuery } from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";
import { label, valueLabel } from "@/shared/lib/format";
import { Disclosure } from "@/shared/ui/disclosure";
import { GraphCanvas } from "./graph-canvas";
import { asOfQuery, graphQuery, type Snapshot } from "./graph-data";
import {
  beliefMatches,
  blastRadius,
  graphEdges,
  graphElements,
  graphNodes,
  nodeName,
  nodeTypes,
  receiptCauseEvents,
} from "./graph-model";
import { edgeStyles } from "./graph-styles";
import { BeliefOpinion, NodeDetail } from "./node-detail";
import { Timeline } from "./timeline";

const arrows = { triangle: "▶", diamond: "◆", tee: "⊣", chevron: "❯" };
const lanes = {
  event: ["Events", "rounded-sm"],
  claim: ["Claims", "rounded-full"],
  belief: ["Beliefs", "rounded-full bg-teal-100"],
  action: ["Actions", "rotate-45 rounded-xs"],
};

function EdgeLegend() {
  return (
    <ul
      aria-label="Edge legend"
      className="flex flex-wrap gap-x-4 gap-y-1 px-3 py-1.5 text-xs text-stone-700"
    >
      {Object.values(edgeStyles).map((edge) => (
        <li key={edge.label} className="flex items-center gap-1">
          <span
            aria-hidden="true"
            className="inline-flex items-center gap-px"
            style={{ color: edge.color }}
          >
            <span
              className="w-5 border-t-2"
              style={{ borderTopStyle: edge.line }}
            />
            {arrows[edge.arrow]}
          </span>
          {edge.label}
        </li>
      ))}
    </ul>
  );
}

export function GraphView({
  customer,
  beliefs,
  receipt,
  tourDate,
}: {
  customer: string;
  beliefs: string[];
  receipt?: string;
  tourDate?: string;
}) {
  const panelId = useId();
  const pickerId = useId();
  const [picked, setPicked] = useState<{
    tourDate?: string;
    snapshot?: Snapshot;
  }>();
  const [blast, setBlast] = useState(beliefs.length > 0 || Boolean(receipt));
  const [selection, setSelection] = useState<string>();
  const [fit, setFit] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(Boolean(tourDate));
  const [inspected, setInspected] = useState(tourDate ? "home_city" : "");
  const latest = useQuery(graphQuery(customer));
  const instant =
    tourDate && latest.data && tourDate + latest.data.valid_at.slice(10);
  const snapshot =
    picked && picked.tourDate === tourDate
      ? picked.snapshot
      : instant
        ? { valid_at: instant, tx_at: instant }
        : undefined;
  const history = useQuery({
    ...graphQuery(customer, snapshot),
    enabled: Boolean(snapshot),
    placeholderData: (previous) => previous ?? latest.data,
  });
  const active = snapshot ? history : latest;
  const meta = useQuery(metaQuery);
  const name =
    meta.data?.customers.find(({ id }) => id === customer)?.name ?? customer;
  const data = active.data;
  const nodes = useMemo(
    () => (data ? graphNodes(data, beliefs) : []),
    [data, beliefs],
  );
  const edges = useMemo(() => (data ? graphEdges(data) : []), [data]);
  const elements = useMemo(() => graphElements(nodes, edges), [nodes, edges]);
  const linked = nodes.filter((node) => beliefMatches(node, beliefs));
  const turn = useQuery({
    ...receiptQuery(customer, receipt ?? ""),
    enabled: Boolean(receipt),
  });
  const causes =
    turn.data?.type === "reliance" ? receiptCauseEvents(turn.data) : undefined;
  const causalEvents = nodes.filter(
    (node) => node.type === "event" && causes?.has(node.id),
  );
  const defaultNode =
    linked[0] ??
    causalEvents[0] ??
    nodes.find((node) =>
      edges.some(
        (edge) => edge.type === "depends_on" && edge.source === node.id,
      ),
    ) ??
    nodes.find((node) => node.type === "belief") ??
    nodes[0];
  const selected = nodes.find(({ id }) => id === selection) ?? defaultNode;
  const selectingWhy =
    selection === undefined && (linked.length > 0 || causalEvents.length > 0);
  const seeds = selectingWhy
    ? (causalEvents.length ? causalEvents : linked).map(({ id }) => id)
    : selected
      ? [selected.id]
      : [];
  const highlight = blast
    ? blastRadius(edges, seeds)
    : { nodes: new Set(seeds), links: new Set<string>() };
  const stale = nodes.filter(({ belief }) => belief?.state === "STALE");
  const attributes = [
    ...new Set(
      (latest.data?.nodes ?? []).flatMap(({ data }) =>
        data.belief ? [data.belief.attribute] : [],
      ),
    ),
  ].sort();
  const attribute =
    inspected || selected?.belief?.attribute || attributes[0] || "";
  const asOf = useQuery({
    ...asOfQuery(customer, attribute, snapshot),
    enabled: inspectorOpen && Boolean(attribute),
  });
  const loadingSnapshot = active.isPlaceholderData;
  const select = useCallback((id: string) => {
    setSelection(id);
    setFit(false);
  }, []);

  return (
    <div className="space-y-2.5">
      <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <div className="flex flex-wrap items-baseline gap-x-3">
          <h1>Justification graph</h1>
          <p className="text-sm text-stone-600">{name}</p>
        </div>
        <Link
          to="/c/$customer"
          params={{ customer }}
          className="inline-flex items-center gap-1.5 text-sm font-medium text-teal-900 hover:underline"
        >
          <ArrowLeft size={15} aria-hidden="true" /> Back to chat
        </Link>
      </header>

      {latest.data && (
        <Timeline
          latest={latest.data}
          snapshot={snapshot}
          onChange={(snapshot) => setPicked({ tourDate, snapshot })}
          busy={
            active.isFetching ||
            active.isError ||
            (inspectorOpen && asOf.isFetching)
          }
        />
      )}
      {active.isPending && <p role="status">Loading the graph…</p>}
      {active.error && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-red-800"
        >
          {active.error.message}
          <button
            type="button"
            className="chat-control"
            onClick={() => void active.refetch()}
          >
            Retry
          </button>
        </div>
      )}

      {data && latest.data && (
        <div className="grid gap-3 lg:h-[clamp(400px,calc(100svh-216px-var(--session-notice-height,0px)-var(--tour-reserved-space,0px)),740px)] lg:grid-cols-[minmax(0,1fr)_minmax(17rem,24%)]">
          <section
            aria-label="Justification graph canvas"
            aria-busy={loadingSnapshot}
            className="relative flex min-h-100 min-w-0 flex-col overflow-hidden rounded-lg border border-stone-200 bg-white lg:min-h-0"
          >
            <div className="flex flex-wrap items-center gap-2 border-b border-stone-200 px-3 py-2">
              <button
                type="button"
                aria-pressed={blast}
                className="chat-control aria-pressed:bg-teal-100"
                onClick={() => setBlast(!blast)}
                disabled={!selected}
              >
                <GitFork aria-hidden="true" size={14} /> Blast radius
              </button>
              {blast && selected && (
                <span
                  role="status"
                  className="text-xs font-medium text-teal-900"
                >
                  {highlight.nodes.size - seeds.length} downstream
                </span>
              )}
              <label htmlFor={pickerId} className="sr-only">
                Select graph node
              </label>
              <select
                id={pickerId}
                className="min-w-0 flex-1 truncate rounded-md border border-stone-300 bg-white px-2 py-1 text-sm"
                value={selected?.id ?? ""}
                onChange={(event) => select(event.currentTarget.value)}
                disabled={!selected}
              >
                {!selected && <option value="">No nodes</option>}
                {nodeTypes.map((type) => (
                  <optgroup key={type} label={lanes[type][0]}>
                    {nodes
                      .filter((node) => node.type === type)
                      .map((node) => (
                        <option key={node.id} value={node.id}>
                          {nodeName(node)}
                        </option>
                      ))}
                  </optgroup>
                ))}
              </select>
              <button
                type="button"
                className="chat-control"
                onClick={() => setFit(!fit)}
                disabled={!selected}
                title={
                  fit ? "Restore readable zoom" : "Show every node at once"
                }
              >
                <Expand aria-hidden="true" size={14} />{" "}
                {fit ? "Reset zoom" : "Fit graph"}
              </button>
            </div>
            <ul
              aria-label="Node legend"
              className="grid grid-cols-[19%_24%_30%_27%] border-b border-stone-200 bg-stone-50 px-3 py-1 text-center text-xs font-medium text-stone-600"
            >
              {nodeTypes.map((type) => (
                <li
                  key={type}
                  className="flex items-center justify-center gap-1.5"
                >
                  <span
                    aria-hidden="true"
                    className={`size-2.5 border border-stone-500 ${lanes[type][1]}`}
                  />
                  {lanes[type][0]}
                </li>
              ))}
            </ul>
            {selected ? (
              <GraphCanvas
                elements={elements}
                selected={selected.id}
                highlight={highlight}
                dim={blast}
                onSelect={select}
                fit={fit}
              />
            ) : (
              <p className="flex flex-1 items-center justify-center text-sm text-stone-600">
                No ledger nodes at this time.
              </p>
            )}
            {loadingSnapshot && (
              <div
                role="status"
                className="absolute inset-0 z-10 grid place-items-center bg-white/70 text-sm font-medium text-stone-900"
              >
                Loading snapshot…
              </div>
            )}
            <div className="border-t border-stone-200">
              <EdgeLegend />
            </div>
          </section>

          <aside
            aria-label="Node details and as-of inspector"
            className="min-w-0 overflow-auto rounded-lg border border-stone-200 bg-white"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-200 px-3 py-2">
              <h2 className="text-sm">Node details</h2>
              <button
                type="button"
                aria-expanded={inspectorOpen}
                aria-controls={panelId}
                className="chat-control text-xs"
                onClick={() => {
                  if (!inspectorOpen && !inspected) setInspected(attribute);
                  setInspectorOpen(!inspectorOpen);
                }}
              >
                As-of inspector
              </button>
            </div>
            <div className="space-y-2.5 p-3">
              {selectingWhy && (
                <p className="text-xs font-medium text-teal-900">
                  {linked.length} linked{" "}
                  {linked.length === 1 ? "belief" : "beliefs"}
                  {receipt && ` · Receipt ${receipt}`}
                </p>
              )}
              {blast && seeds.length > 0 && (
                <Disclosure label="Highlighted nodes">
                  <ul
                    aria-label="Highlighted graph nodes"
                    className="space-y-1 text-xs"
                  >
                    {nodes
                      .filter(({ id }) => highlight.nodes.has(id))
                      .map((node) => (
                        <li key={node.id}>{nodeName(node)}</li>
                      ))}
                  </ul>
                </Disclosure>
              )}
              <div className="space-y-1.5 rounded-md bg-stone-50 px-2.5 py-2">
                <p
                  aria-live="polite"
                  className="text-sm font-semibold text-stone-800"
                >
                  {stale.length} STALE{" "}
                  {stale.length === 1 ? "belief" : "beliefs"}
                </p>
                {stale.length > 0 && (
                  <ul
                    aria-label="Stale beliefs"
                    className="flex flex-wrap gap-1"
                  >
                    {stale.map((node) => (
                      <li key={node.id}>
                        <button
                          type="button"
                          title={nodeName(node)}
                          onClick={() => select(node.id)}
                          className="rounded border border-dashed border-amber-500 bg-amber-50 px-1.5 py-0.5 text-xs font-medium text-amber-950 hover:bg-amber-100"
                        >
                          {label(node.label)}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div id={panelId} hidden={!inspectorOpen} className="space-y-2.5">
                <label className="grid gap-1 text-xs font-semibold text-stone-700">
                  Belief at selected time
                  <select
                    value={attribute}
                    onChange={(event) =>
                      setInspected(event.currentTarget.value)
                    }
                    className="rounded-md border border-stone-300 bg-white p-1.5 text-sm font-normal text-stone-900"
                  >
                    {!attribute && <option value="">No attributes</option>}
                    {attributes.map((attribute) => (
                      <option key={attribute} value={attribute}>
                        {label(attribute)}
                      </option>
                    ))}
                  </select>
                </label>
                {attribute && (asOf.isPending || asOf.isPlaceholderData) && (
                  <p role="status" className="text-sm">
                    Loading as-of belief…
                  </p>
                )}
                {asOf.error && (
                  <p role="alert" className="text-sm text-red-800">
                    {asOf.error.message}
                  </p>
                )}
                {asOf.data && !asOf.isPlaceholderData && (
                  <section aria-label="Historical belief" className="space-y-2">
                    {asOf.data.belief ? (
                      <BeliefOpinion belief={asOf.data.belief} />
                    ) : (
                      <p className="text-sm">No belief at this time.</p>
                    )}
                    {asOf.data.changed && asOf.data.current && (
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-stone-200 pt-2 text-xs">
                        <span className="text-stone-600">Current memory</span>
                        <strong className="wrap-break-word">
                          {valueLabel(
                            asOf.data.current.value,
                            asOf.data.current.attribute,
                          )}
                        </strong>
                        <BeliefState state={asOf.data.current.state} />
                      </div>
                    )}
                  </section>
                )}
              </div>
              {!inspectorOpen && selected && !loadingSnapshot && (
                <NodeDetail
                  node={selected}
                  nodes={nodes}
                  onSelect={select}
                  clock={latest.data.valid_at}
                />
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
