import { queryOptions } from "@tanstack/react-query";
import { api } from "./client";

export const metaQuery = queryOptions({
  queryKey: ["meta"],
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET("/api/meta", {
      signal,
      cache: "no-store",
    });
    if (!data) {
      throw new Error(error?.detail ?? "Could not load demo metadata.");
    }
    return data;
  },
});
