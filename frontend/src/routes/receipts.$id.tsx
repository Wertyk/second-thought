import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ForgetReceiptView } from "@/features/forget-receipt/forget-receipt";
import { ReceiptCard } from "@/features/receipt-card/receipt-card";
import { useTour } from "@/features/tour/tour-context";
import { receiptByIdQuery } from "@/shared/api/memory-queries";
import { metaQuery } from "@/shared/api/meta";

export const Route = createFileRoute("/receipts/$id")({
  component: Receipt,
});

function Receipt() {
  const { id } = Route.useParams();
  const tour = useTour();
  const receipt = useQuery(receiptByIdQuery(id));
  const { error, isFetching, isPending } = receipt;
  const data = error || isFetching ? undefined : receipt.data;
  const { data: meta } = useQuery({
    ...metaQuery,
    enabled: data?.type === "reliance",
  });

  if (data?.type === "forget") {
    return (
      <ForgetReceiptView
        key={data.id}
        receipt={data}
        presenter={Boolean(tour?.search.autoplay && tour.search.tour === 3)}
        guided={tour?.search.tour === 3 && !tour.search.autoplay}
        remaining={
          <Link
            to="/me/$customer"
            params={{ customer: data.subject }}
            className="case-link"
          >
            See what remains
          </Link>
        }
      />
    );
  }

  return (
    <div className="space-y-4">
      <h1>{data?.agent === "baseline" ? "Baseline receipt" : "Receipt"}</h1>
      {(isPending || isFetching) && <p role="status">Loading receipt…</p>}
      {error && (
        <p role="alert" className="text-doubt">
          Receipt unavailable. {error.message}
        </p>
      )}
      {data && (
        <>
          <p className="break-all font-mono text-sm text-body">{data.id}</p>
          <ReceiptCard receipt={data} now={meta?.now ?? null} />
        </>
      )}
    </div>
  );
}
