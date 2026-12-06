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

export const erasureCounts = [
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
  {
    field: "summaries_rewritten",
    tile: "Summaries rewritten",
    step: "Summary rewritten",
  },
] as const;

export function cascadeSteps({
  erased,
  hygiene,
  tombstone,
  restriction,
}: ForgetReceipt) {
  const steps = erasureCounts
    .filter(({ field }) => erased[field] > 0)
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
