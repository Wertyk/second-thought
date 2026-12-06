import { useQueries, useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { inspectorQuery } from "@/features/inspector/inspector-data";
import { receiptQuery } from "@/shared/api/memory-queries";
import { demoDateTime, label, valueLabel } from "@/shared/lib/format";

export const Route = createFileRoute("/log/$customer")({
  component: Ledger,
});

function Ledger() {
  const { customer } = Route.useParams();
  const ledger = useQuery(inspectorQuery(customer));
  const ids = [
    ...new Set(ledger.data?.revoked.map(({ receipt_id }) => receipt_id)),
  ];
  const receipts = useQueries({
    queries: ids.map((id) => receiptQuery(customer, id)),
  });
  const receiptByEvent = new Map<string, string>();
  for (const { data } of receipts) {
    if (data?.type !== "forget" || data.subject !== customer) continue;
    for (const id of data.events_shredded ?? [])
      receiptByEvent.set(id, data.id);
  }
  const events = (ledger.data?.events ?? []).toSorted(
    (a, b) => Date.parse(a.recorded_at) - Date.parse(b.recorded_at),
  );

  return (
    <div className="space-y-3">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h1>Ledger</h1>
          {ledger.data && (
            <p className="text-sm">{ledger.data.customer.name}</p>
          )}
        </div>
        <Link to="/c/$customer" params={{ customer }} className="chat-control">
          Back to chat
        </Link>
      </header>
      {ledger.isPending && <p role="status">Loading ledger…</p>}
      {ledger.error && <p role="alert">{ledger.error.message}</p>}
      {receipts.some(({ isError }) => isError) && (
        <p role="status">Some forget receipt links could not be loaded.</p>
      )}
      {ledger.data && events.length === 0 && <p>No events recorded.</p>}
      {events.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-stone-200 bg-white">
          <table
            aria-label="Ledger events"
            className="w-full text-left text-sm"
          >
            <thead className="bg-stone-100">
              <tr>
                {["Event", "Recorded", "Channel", "Payload"].map((heading) => (
                  <th scope="col" key={heading} className="px-3 py-2">
                    {heading}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-200">
              {events.map((event) => {
                const receipt = receiptByEvent.get(event.id);
                const destroyed = event.status === "shredded";
                return (
                  <tr key={event.id} className="align-top">
                    <th
                      scope="row"
                      className="max-w-28 truncate px-3 py-2 font-mono"
                      title={event.id}
                    >
                      {event.id}
                    </th>
                    <td className="px-3 py-2">
                      <time
                        className="whitespace-nowrap"
                        dateTime={event.recorded_at}
                      >
                        {demoDateTime(event.recorded_at, event.recorded_at)}
                      </time>
                    </td>
                    <td className="px-3 py-2">
                      {destroyed ? "—" : label(event.channel)}
                    </td>
                    <td className="space-y-1 px-3 py-2 wrap-anywhere">
                      {destroyed ? (
                        <>
                          <p className="font-medium">Payload destroyed</p>
                          {receipt && (
                            <Link
                              className="text-teal-900 underline underline-offset-2"
                              to="/receipts/$id"
                              params={{ id: receipt }}
                            >
                              View forget receipt
                            </Link>
                          )}
                        </>
                      ) : (
                        <>
                          {event.text && <p>{event.text}</p>}
                          {Object.entries(event.fields ?? {}).map(
                            ([attribute, value]) => (
                              <p key={attribute}>
                                {label(attribute)} · {valueLabel(value)}
                              </p>
                            ),
                          )}
                        </>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
