import type { QueryClient } from "@tanstack/react-query";
import { api, apiError } from "./client";

export async function resetDemo(client: QueryClient) {
  const { data, error } = await api.POST("/api/session/reset");
  if (!data) throw apiError(error?.detail, "Could not reset the demo.");
  // Drop session-derived data, including local chat transcripts.
  await client.resetQueries();
}
