import { motion, useReducedMotion } from "motion/react";
import type { components } from "@/shared/api/schema";
import { beliefAppearance } from "@/shared/lib/state-styles";
import { StatusPill } from "@/shared/ui/status-pill";

export function BeliefState({
  state,
}: {
  state: components["schemas"]["BeliefState"];
}) {
  const reduceMotion = useReducedMotion();

  return (
    <motion.span
      key={state}
      initial={state === "STALE" && !reduceMotion ? { opacity: 0.65 } : false}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.18 }}
      className="inline-flex"
    >
      <StatusPill appearance={beliefAppearance[state]}>{state}</StatusPill>
    </motion.span>
  );
}
