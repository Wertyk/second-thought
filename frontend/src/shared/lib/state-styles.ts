import {
  CircleCheck,
  CircleHelp,
  CirclePause,
  CirclePlay,
  CircleX,
  Clock3,
  GitCompareArrows,
  LockKeyhole,
  ShieldCheck,
  ShieldX,
  TriangleAlert,
} from "lucide-react";
import type { components } from "@/shared/api/schema";
import type { StatusAppearance } from "@/shared/ui/status-pill";

type State = components["schemas"]["BeliefState"];
type ActionState = components["schemas"]["ActionState"];

export const beliefAppearance = {
  KNOWN: {
    icon: ShieldCheck,
    styles: "border-solid border-emerald-500 bg-emerald-50 text-emerald-900",
  },
  LIKELY: {
    icon: CircleCheck,
    styles: "border-double border-3 border-teal-500 bg-teal-50 text-teal-900",
  },
  UNSURE: {
    icon: CircleHelp,
    styles: "border-dotted border-stone-500 bg-stone-50 text-stone-800",
  },
  CONTESTED: {
    icon: TriangleAlert,
    styles: "border-dashed border-orange-500 bg-orange-50 text-orange-900",
  },
  STALE: {
    icon: Clock3,
    styles: "border-dashed border-amber-500 bg-amber-50 text-amber-900",
  },
  SUPERSEDED: {
    icon: GitCompareArrows,
    styles:
      "border-double border-3 border-stone-500 bg-stone-100 text-stone-800",
  },
  REVOKED: {
    icon: ShieldX,
    styles: "border-solid border-stone-900 bg-stone-900 text-white",
  },
} satisfies Record<State, StatusAppearance>;

export const actionAppearance = {
  ACTIVE: {
    icon: CirclePlay,
    styles: "border-solid border-stone-500 bg-stone-50 text-stone-800",
  },
  HELD: {
    icon: LockKeyhole,
    styles: "border-dotted border-orange-500 bg-orange-50 text-orange-900",
  },
  PAUSED: {
    icon: CirclePause,
    styles: "border-dashed border-amber-500 bg-amber-50 text-amber-900",
  },
  EXECUTED: {
    icon: CircleCheck,
    styles: "border-solid border-emerald-500 bg-emerald-50 text-emerald-900",
  },
  CANCELLED: {
    icon: CircleX,
    styles:
      "border-double border-3 border-stone-500 bg-stone-100 text-stone-800",
  },
} satisfies Record<ActionState, StatusAppearance>;
