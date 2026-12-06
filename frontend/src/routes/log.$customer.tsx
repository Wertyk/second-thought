import { useQueries, useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { inspectorQuery, receiptQuery } from "@/shared/api/memory-queries";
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

  const invalidators = new Set(
    Object.values(ledger.data?.groups ?? {}).flatMap((beliefs) =>
      beliefs.flatMap(({ flags }) =>
        flags
          .filter(({ code }) => code === "invalidation")
          .map(({ event_id }) => event_id),
      ),
    ),
  );

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-2">
        <div className="space-y-2">
          <p className="eyebrow">
            {customer}
            {ledger.data && ` · ${ledger.data.customer.name}`} · Append-only
          </p>
          <h1>Ledger</h1>
          <p>
            Every recorded event keeps its place. Shredded rows link to their
            forget receipt when available.
          </p>
        </div>
        <Link to="/c/$customer" params={{ customer }} className="case-link">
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
        <div className="case-table-box">
          <table
            aria-label="Ledger events"
            className="case-table w-full min-w-[42rem] text-left text-sm"
          >
            <thead className="bg-panel">
              <tr>
                {["Event", "Observed", "Recorded", "Source", "Payload"].map(
                  (heading) => (
                    <th scope="col" key={heading} className="px-3 py-2">
                      {heading}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-rule">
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
                        className="font-mono text-xs whitespace-nowrap"
                        dateTime={event.observed_at}
                      >
                        {demoDateTime(event.observed_at, event.observed_at)}
                      </time>
                    </td>
                    <td className="px-3 py-2">
                      <time
                        className="font-mono text-xs whitespace-nowrap"
                        dateTime={event.recorded_at}
                      >
                        {demoDateTime(event.recorded_at, event.recorded_at)}
                      </time>
                    </td>
                    <td className="px-3 py-2">
                      {destroyed ? (
                        "—"
                      ) : (
                        <>
                          {label(event.channel)}
                          <span className="eyebrow block">
                            {event.verified ? "Verified" : "Unverified"}
                          </span>
                        </>
                      )}
                    </td>
                    <td className="space-y-1 px-3 py-2 wrap-anywhere">
                      {destroyed ? (
                        <>
                          <p className="redaction">Payload destroyed</p>
                          {receipt && (
                            <Link
                              className="case-link"
                              to="/receipts/$id"
                              params={{ id: receipt }}
                            >
                              View forget receipt
                            </Link>
                          )}
                        </>
                      ) : (
                        <>
                          {event.text && (
                            <p>
                              {invalidators.has(event.id) ? (
                                <mark>{event.text}</mark>
                              ) : (
                                event.text
                              )}
                            </p>
                          )}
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
