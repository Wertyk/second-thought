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

const verified = "border-solid border-verified bg-verified text-ground";
const doubt = "border-solid border-doubt bg-doubt text-ground";

export const beliefAppearance = {
  KNOWN: { icon: ShieldCheck, styles: verified },
  LIKELY: {
    icon: CircleCheck,
    styles: "border-solid border-verified bg-ground text-verified",
  },
  UNSURE: {
    icon: CircleHelp,
    styles: "border-dashed border-doubt bg-ground text-doubt",
  },
  CONTESTED: { icon: TriangleAlert, styles: doubt },
  STALE: {
    icon: Clock3,
    styles: "border-dashed border-muted bg-panel text-muted",
  },
  SUPERSEDED: {
    icon: GitCompareArrows,
    styles: "border-solid border-muted bg-offset text-muted line-through",
  },
  REVOKED: {
    icon: ShieldX,
    styles: "border-solid border-ink bg-ink text-ground",
  },
} satisfies Record<State, StatusAppearance>;

export const actionAppearance = {
  ACTIVE: {
    icon: CirclePlay,
    styles: "border-solid border-verified bg-ground text-verified",
  },
  HELD: {
    icon: LockKeyhole,
    styles: "border-dashed border-doubt bg-ground text-doubt",
  },
  PAUSED: { icon: CirclePause, styles: doubt },
  EXECUTED: {
    icon: CircleCheck,
    styles: "border-solid border-muted bg-muted text-ground",
  },
  CANCELLED: {
    icon: CircleX,
    styles: "border-solid border-muted bg-offset text-muted line-through",
  },
} satisfies Record<ActionState, StatusAppearance>;

export const signatureAppearance = {
  valid: { icon: ShieldCheck, styles: verified },
  invalid: { icon: ShieldX, styles: doubt },
} satisfies Record<string, StatusAppearance>;
