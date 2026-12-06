import { createContext, useContext } from "react";
import type { components } from "@/shared/api/schema";
import type { Step, TourSearch } from "./tour-state";

export const TourContext = createContext<{
  search: TourSearch;
  busy: boolean;
  error: string | undefined;
  subject: string | undefined;
  forgetPreview: components["schemas"]["ForgetPreview"] | undefined;
  reset: () => void;
  start: (step?: Step) => void;
  act: () => void;
} | null>(null);

export function useTour() {
  return useContext(TourContext);
}
