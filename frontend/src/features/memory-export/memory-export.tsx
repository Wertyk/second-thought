import { useMutation } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { api, apiError } from "@/shared/api/client";
import { memoryProvenance } from "./provenance";

export function MemoryExport({ customer }: { customer: string }) {
  const download = useMutation({
    mutationFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{id}/graph", {
        params: { path: { id: customer } },
        cache: "no-store",
      });
      if (!data)
        throw apiError(error?.detail, "Could not load memory for export.");
      const json = JSON.stringify(memoryProvenance(data), null, 2);
      const url = URL.createObjectURL(
        new Blob([json], { type: "application/json" }),
      );
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `second-thought-memory-${customer}.json`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
  });
  return (
    <div>
      <button
        type="button"
        className="chat-control"
        disabled={download.isPending}
        onClick={() => download.mutate()}
      >
        <Download size={15} aria-hidden="true" />
        {download.isPending ? "Preparing export…" : "Export my memory (JSON)"}
      </button>
      {download.error && (
        <p role="alert" className="mt-1 text-sm text-red-800">
          {download.error.message}
        </p>
      )}
    </div>
  );
}
