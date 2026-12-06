import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { metaQuery } from "@/shared/api/meta";

export const Route = createFileRoute("/")({ component: Home });

function Home() {
  const { data, error, isPending } = useQuery(metaQuery);

  return (
    <div className="space-y-6">
      <h1>Demo</h1>
      {isPending && <p role="status">Loading demo metadata…</p>}
      {error && <p role="alert">{error.message}</p>}
      {data && (
        <>
          <dl className="grid gap-4 rounded-lg border border-stone-200 bg-white p-5 sm:grid-cols-2">
            <div>
              <dt className="text-sm text-stone-600">Engine</dt>
              <dd>{data.engine}</dd>
            </div>
            <div>
              <dt className="text-sm text-stone-600">Demo clock</dt>
              <dd>
                <time dateTime={data.now}>{data.now}</time>
              </dd>
            </div>
          </dl>
          <section aria-labelledby="customers">
            <h2 id="customers">Customers</h2>
            <ul className="mt-2 space-y-2">
              {data.customers.map((customer) => (
                <li key={customer.id}>
                  <Link
                    className="text-sky-800 underline underline-offset-2"
                    to="/c/$customer"
                    params={{ customer: customer.id }}
                  >
                    {customer.name}
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
