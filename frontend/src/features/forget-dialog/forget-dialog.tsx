import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, apiError } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { Modal } from "@/shared/ui/modal";

type Schema = components["schemas"];

export type ForgetSelection = {
  name: string;
  request: Schema["ForgetRequest"];
};

export function BlastRadius({ preview }: { preview: Schema["ForgetPreview"] }) {
  const { counts } = preview;
  const rows = [
    ["Events affected", preview.affected_events.length],
    ["Claims deleted", counts.claims_deleted],
    ["Beliefs revoked", counts.beliefs_revoked],
    ["Vectors deleted", counts.vectors_deleted],
    ["Summaries rewritten", counts.summaries_rewritten],
    ["Actions paused", preview.paused_actions.length],
    ["Judgments deleted", preview.judgments_deleted ?? 0],
  ] as const;

  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">Blast radius</h3>
      <dl className="grid gap-px overflow-hidden rounded-lg border border-stone-200 bg-stone-200 sm:grid-cols-2">
        {rows.map(([name, count]) => (
          <div
            className="flex items-center justify-between gap-2 bg-stone-50 px-3 py-2"
            key={name}
          >
            <dt className="text-sm text-stone-700">{name}</dt>
            <dd className="text-sm font-semibold tabular-nums">{count}</dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-stone-700">
        {counts.events_shredded} events will be shredded.
      </p>
    </div>
  );
}

export function ForgetDialog({
  customer,
  selection,
  onClose,
  onForgotten,
}: {
  customer: string;
  selection: ForgetSelection;
  onClose: () => void;
  onForgotten: (receipt: Schema["ForgetReceipt"]) => Promise<void>;
}) {
  const everything = selection.request.kind === "subject";
  const [acknowledged, setAcknowledged] = useState(false);
  const params = { path: { id: customer } };
  const preview = useQuery({
    queryKey: ["forget-preview", customer, selection.request],
    queryFn: async ({ signal }) => {
      const { data, error } = await api.POST(
        "/api/subjects/{id}/forget/preview",
        {
          params,
          body: selection.request,
          signal,
        },
      );
      if (!data) throw apiError(error?.detail, "Could not preview forgetting.");
      return data;
    },
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const forget = useMutation({
    mutationFn: async (request: Schema["ForgetRequest"]) => {
      const { data, error } = await api.POST("/api/subjects/{id}/forget", {
        params,
        body: request,
      });
      if (!data) throw apiError(error?.detail, "Could not forget this memory.");
      return data.receipt;
    },
    onSuccess: onForgotten,
  });
  const canForget =
    preview.isSuccess &&
    !preview.isFetching &&
    !forget.isPending &&
    (!everything || acknowledged);

  return (
    <Modal
      title={
        everything ? "Forget everything about me" : `Forget ${selection.name}`
      }
      description="Forgetting permanently removes matching memory and its dependent data, and can pause actions that rely on it."
      onClose={onClose}
      pending={forget.isPending}
    >
      {preview.isFetching && (
        <p role="status" className="text-sm">
          Loading preview…
        </p>
      )}
      {preview.isError && (
        <div className="space-y-2">
          <p role="alert" className="text-sm text-red-800">
            {preview.error.message}
          </p>
          <button
            type="button"
            className="chat-control"
            onClick={() => void preview.refetch()}
          >
            Retry preview
          </button>
        </div>
      )}
      {preview.isSuccess && <BlastRadius preview={preview.data} />}
      {preview.isSuccess && everything && (
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-1 accent-teal-800"
            checked={acknowledged}
            disabled={forget.isPending}
            onChange={(event) => setAcknowledged(event.target.checked)}
          />
          I understand this permanently removes all memory about me.
        </label>
      )}
      {forget.error && (
        <p role="alert" className="text-sm text-red-800">
          {forget.error.message}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2 border-t border-stone-200 pt-4">
        <button
          type="button"
          className="chat-control"
          disabled={forget.isPending}
          onClick={onClose}
        >
          Cancel
        </button>
        <button
          type="button"
          className="memory-destructive"
          disabled={!canForget}
          onClick={() => {
            if (canForget) forget.mutate(preview.data.request);
          }}
        >
          {forget.isPending ? "Forgetting…" : "Confirm forgetting"}
        </button>
      </div>
    </Modal>
  );
}
