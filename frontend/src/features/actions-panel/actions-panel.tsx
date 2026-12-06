import { ListChecks } from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import type { components } from "@/shared/api/schema";
import { label } from "@/shared/lib/format";
import { actionAppearance } from "@/shared/lib/state-styles";
import { Disclosure } from "@/shared/ui/disclosure";
import { StatusPill } from "@/shared/ui/status-pill";

type Action = components["schemas"]["Action"];

function LoggedAction({ action }: { action: Action }) {
  const reduceMotion = useReducedMotion();

  return (
    <motion.li
      key={action.state}
      initial={
        action.state === "PAUSED" && !reduceMotion ? { opacity: 0.65 } : false
      }
      animate={{ opacity: 1 }}
      transition={{ duration: 0.18 }}
      className="rounded-md border border-stone-200 bg-white px-3 py-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-semibold">
          {label(action.kind)}{" "}
          <span className="ml-1 text-xs font-normal text-stone-600">
            {action.id}
          </span>
        </p>
        <StatusPill appearance={actionAppearance[action.state]}>
          {action.state}
        </StatusPill>
      </div>
      <p className="mt-1 text-xs text-stone-700">{action.reason}</p>
      {action.cause_event_id && (
        <p className="mt-0.5 text-xs text-stone-700">
          Cause event{" "}
          <strong className="font-medium">{action.cause_event_id}</strong>
        </p>
      )}
    </motion.li>
  );
}

type ActionsPanelProps = {
  actions: Action[];
  focusKind?: string | null;
  pending?: boolean;
  error?: string;
};

export function ActionsPanel({
  actions,
  focusKind,
  pending,
  error,
}: ActionsPanelProps) {
  const relevant = actions.findLast(({ kind }) => kind === focusKind);

  return (
    <section aria-label="Action log" className="space-y-2">
      <h3 className="inline-flex items-center gap-2 text-sm font-semibold">
        <ListChecks aria-hidden="true" size={15} className="text-stone-600" />{" "}
        Action log
      </h3>
      {pending && (
        <p role="status" className="text-sm text-stone-700">
          Loading actions…
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-800">
          {error}
        </p>
      )}
      {relevant && actions.length > 1 ? (
        <>
          <ActionList actions={[relevant]} />
          <Disclosure key={relevant.id} label="Other logged actions">
            <ActionList
              actions={actions.filter(({ id }) => id !== relevant.id)}
            />
          </Disclosure>
        </>
      ) : actions.length > 0 ? (
        <ActionList actions={actions} />
      ) : (
        !pending &&
        !error && <p className="text-sm text-stone-700">No actions recorded.</p>
      )}
    </section>
  );
}

function ActionList({ actions }: { actions: Action[] }) {
  return (
    <ul className="space-y-1.5">
      {actions.map((action) => (
        <LoggedAction key={action.id} action={action} />
      ))}
    </ul>
  );
}
