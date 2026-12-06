import createClient from "openapi-fetch";
import type { paths } from "./schema";

export const api = createClient<paths>({ credentials: "same-origin" });

export function apiError(detail: unknown, fallback: string) {
  return new Error(typeof detail === "string" ? detail : fallback);
}
