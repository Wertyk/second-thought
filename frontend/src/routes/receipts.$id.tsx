import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { ForgetReceiptView } from "@/features/forget-receipt/forget-receipt";
import { ReceiptCard } from "@/features/receipt-card/receipt-card";
import { receiptByIdQuery } from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";

export const Route = createFileRoute("/receipts/$id")({
  component: Receipt,
});

function Receipt() {
  const { id } = Route.useParams();
  const { data, error, isPending } = useQuery(receiptByIdQuery(id));
  const { data: meta } = useQuery({
    ...metaQuery,
    enabled: data?.type === "reliance",
  });

  if (data?.type === "forget") {
    return <ForgetReceiptView key={data.id} receipt={data} />;
  }

  return (
    <div className="space-y-4">
      <h1>Receipt</h1>
      {isPending && <p role="status">Loading receipt…</p>}
      {error && (
        <p role="alert" className="text-red-800">
          {error.message}
        </p>
      )}
      {data && (
        <>
          <p className="break-all font-mono text-sm text-stone-700">
            {data.id}
          </p>
          <ReceiptCard receipt={data} now={meta?.now ?? null} />
        </>
      )}
    </div>
  );
}
