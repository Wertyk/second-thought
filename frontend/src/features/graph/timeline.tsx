import { Pause, Play } from "lucide-react";
import { useEffect, useId, useMemo, useState } from "react";
import { demoDate, demoDateTime } from "@/shared/lib/format";
import type { Snapshot } from "./graph-data";
import type { Graph } from "./graph-model";

type Tick = { snapshot?: Snapshot; time: string; events: string[] };

const playDelay = 900;

function snapshotKey(snapshot?: Snapshot) {
  return snapshot
    ? `${Date.parse(snapshot.valid_at)}/${Date.parse(snapshot.tx_at)}`
    : "latest";
}

export function timelineTicks(graph: Graph, date?: Snapshot): Tick[] {
  const ticks = new Map<string, Tick>();
  for (const event of graph.timeline) {
    const snapshot = { valid_at: event.observed_at, tx_at: event.recorded_at };
    if (
      Date.parse(snapshot.valid_at) > Date.parse(graph.valid_at) ||
      Date.parse(snapshot.tx_at) > Date.parse(graph.tx_at)
    )
      continue;
    const key = snapshotKey(snapshot);
    const tick = ticks.get(key);
    if (tick) tick.events.push(event.id);
    else
      ticks.set(key, { snapshot, time: event.observed_at, events: [event.id] });
  }
  if (date && !ticks.has(snapshotKey(date))) {
    ticks.set(snapshotKey(date), {
      snapshot: date,
      time: date.valid_at,
      events: [],
    });
  }
  return [
    ...[...ticks.values()].sort(
      (a, b) =>
        Date.parse(a.time) - Date.parse(b.time) ||
        Date.parse(a.snapshot?.tx_at ?? a.time) -
          Date.parse(b.snapshot?.tx_at ?? b.time),
    ),
    { time: graph.valid_at, events: [] },
  ];
}

export function Timeline({
  latest,
  snapshot,
  onChange,
  busy,
}: {
  latest: Graph;
  snapshot?: Snapshot;
  onChange: (snapshot?: Snapshot) => void;
  busy: boolean;
}) {
  const listId = useId();
  const clock = latest.valid_at;
  const [pickedDate, setPickedDate] = useState<Snapshot>();
  const [playing, setPlaying] = useState(false);
  const ticks = useMemo(
    () => timelineTicks(latest, pickedDate ?? snapshot),
    [latest, pickedDate, snapshot],
  );
  const end = ticks.length - 1;
  const index = ticks.findIndex(
    (tick) => snapshotKey(tick.snapshot) === snapshotKey(snapshot),
  );
  const position = index >= 0 ? index : end;
  const activeTime = snapshot?.valid_at ?? clock;
  const activeTick = ticks[position];
  const date = demoDate(activeTime, clock);
  const first = ticks[0]?.time ?? clock;
  const displayTime = demoDateTime(activeTime, clock);
  const historical = snapshot !== undefined;
  const activeLabel = historical
    ? [activeTick?.events.join(", "), displayTime].filter(Boolean).join(" · ")
    : `Latest · ${displayTime}`;

  useEffect(() => {
    if (!playing || busy || position >= end) return;
    const timer = window.setTimeout(() => {
      if (position + 1 === end) setPlaying(false);
      onChange(ticks[position + 1]?.snapshot);
    }, playDelay);
    return () => window.clearTimeout(timer);
  }, [busy, end, onChange, playing, position, ticks]);

  function select(index: number) {
    setPlaying(false);
    onChange(ticks[index]?.snapshot);
  }

  return (
    <section
      aria-label="Ledger timeline"
      className="rounded-lg border border-stone-200 bg-white px-3 py-2 sm:px-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <label htmlFor={`${listId}-slider`} className="text-sm font-semibold">
          Ledger timeline
        </label>
        <p className="text-sm font-semibold text-teal-950">
          <time
            dateTime={activeTime}
            title={`Valid at ${activeTime}\nRecorded by ${snapshot?.tx_at ?? latest.tx_at}`}
          >
            {activeLabel}
          </time>
        </p>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
        <button
          type="button"
          className="chat-control min-w-20 justify-center"
          disabled={end === 0 || (busy && !playing)}
          onClick={() => {
            if (!playing && position === end) onChange(ticks[0]?.snapshot);
            setPlaying(!playing);
          }}
        >
          {playing ? (
            <Pause size={13} aria-hidden="true" />
          ) : (
            <Play size={13} aria-hidden="true" />
          )}
          {playing ? "Pause" : "Play"}
        </button>
        <div className="min-w-32 flex-1">
          <input
            id={`${listId}-slider`}
            aria-valuetext={activeLabel}
            className="block h-6 w-full cursor-pointer accent-teal-800 disabled:cursor-default"
            type="range"
            min={0}
            max={end}
            step={1}
            value={position}
            list={listId}
            onChange={(event) => select(event.currentTarget.valueAsNumber)}
            disabled={end === 0}
          />
          <datalist id={listId}>
            {ticks.map(({ events, snapshot, time }, index) => (
              <option
                key={snapshotKey(snapshot)}
                value={index}
                label={events.join(", ") || demoDateTime(time, clock)}
              />
            ))}
          </datalist>
          <div className="flex justify-between px-1 text-[11px] leading-3 text-stone-600">
            <time dateTime={first}>{demoDateTime(first, clock)}</time>
            <span>Latest</span>
          </div>
        </div>
        <label className="flex items-center gap-2 text-sm text-stone-700">
          As-of date
          <input
            aria-label="As-of date"
            className="rounded-md border border-stone-300 px-1.5 py-0.5 text-sm text-stone-900"
            type="date"
            min={demoDate(first, clock)}
            max={demoDate(clock, clock)}
            value={date}
            onChange={(event) => {
              const input = event.currentTarget;
              if (!input.value || !input.validity.valid) return;
              const instant = input.value + clock.slice(10);
              const snapshot = { valid_at: instant, tx_at: instant };
              setPlaying(false);
              setPickedDate(snapshot);
              onChange(snapshot);
            }}
          />
        </label>
      </div>
    </section>
  );
}
