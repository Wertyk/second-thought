import type { components } from "@/shared/api/schema";
import { label } from "@/shared/lib/format";

export type ForgetReceipt = components["schemas"]["ForgetReceipt"];

export async function verifySignature(
  receipt: ForgetReceipt,
  signal?: AbortSignal,
) {
  const { data, error } = await api.POST("/api/receipts/verify", {
    body: { receipt },
    signal,
  });
  if (!data) throw apiError(error?.detail, "Could not verify the signature.");
  return data;
}

export const verificationQuery = (receipt?: ForgetReceipt) =>
  queryOptions({
    queryKey: ["receipt-verification", receipt?.id, receipt?.signature],
    queryFn: ({ signal }) => {
      if (!receipt) throw new Error("Receipt unavailable.");
      return verifySignature(receipt, signal);
    },
    enabled: Boolean(receipt),
    staleTime: Infinity,
  });

const cascadeCounts = [
  { field: "events_shredded", tile: "Events shredded", step: "DEK destroyed" },
  { field: "claims_deleted", tile: "Claims deleted", step: "Claims deleted" },
  {
    field: "beliefs_revoked",
    tile: "Beliefs revoked",
    step: "Beliefs revoked",
  },
  {
    field: "vectors_deleted",
    tile: "Vectors deleted",
    step: "Vectors deleted",
  },
] as const;

export function erasureCounts(erased: ForgetReceipt["erased"]) {
  const counts = cascadeCounts.map<{
    tile: string;
    step: string;
    count: number;
  }>(({ field, tile, step }) => ({
    tile,
    step,
    count: erased[field],
  }));
  if ("summaries_shredded" in erased) {
    if (erased.siblings_shredded) {
      counts.push({
        tile: "Restating siblings shredded",
        step: "Restating siblings shredded",
        count: erased.siblings_shredded,
      });
    }
    counts.push({
      tile: "Summaries shredded",
      step: "Summary shredded",
      count: erased.summaries_shredded,
    });
  }
  return counts;
}

export function cascadeSteps({
  erased,
  hygiene,
  tombstone,
  restriction,
}: ForgetReceipt) {
  const steps = erasureCounts(erased)
    .filter(({ count }) => count > 0)
    .map<string>(({ step }) => step);

  if (erased.fts_rebuilt || hygiene.fts_rebuilt) steps.push("Indexes rebuilt");
  if (hygiene.wal_checkpointed && hygiene.vacuumed) {
    steps.push("WAL checkpoint and VACUUM");
  } else if (hygiene.wal_checkpointed) {
    steps.push("WAL checkpoint");
  } else if (hygiene.vacuumed) {
    steps.push("VACUUM");
  }
  if (tombstone) steps.push("Tombstone written");
  if (restriction) {
    steps.push(`Purpose restriction applied · ${label(restriction.purpose)}`);
  }
  return steps;
}

export function tamperReceipt(receipt: ForgetReceipt): ForgetReceipt {
  return {
    ...receipt,
    hygiene: { ...receipt.hygiene, vacuumed: !receipt.hygiene.vacuumed },
  };
}

import { queryOptions } from "@tanstack/react-query";
import { api, apiError } from "@/shared/api/client";
