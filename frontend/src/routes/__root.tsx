import { useQuery } from "@tanstack/react-query";
import {
  createRootRoute,
  Link,
  Outlet,
  retainSearchParams,
  useMatchRoute,
} from "@tanstack/react-router";
import { DemoTour } from "@/features/tour/demo-tour";
import { readTourSearch, tourKeys } from "@/features/tour/tour-state";
import { metaQuery } from "@/shared/api/meta";

export const Route = createRootRoute({
  validateSearch: readTourSearch,
  search: { middlewares: [retainSearchParams([...tourKeys])] },
  component: Layout,
  notFoundComponent: () => <h1>Page not found</h1>,
});

function Layout() {
  const search = Route.useSearch();
  const { data: meta } = useQuery(metaQuery);
  const matchRoute = useMatchRoute();
  const wide =
    matchRoute({ to: "/c/$customer" }) ||
    matchRoute({ to: "/graph/$customer" }) ||
    (search.autoplay && matchRoute({ to: "/receipts/$id" }));
  const medium = matchRoute({ to: "/me/$customer" }) || matchRoute({ to: "/" });
  const width = wide ? "max-w-[90rem]" : medium ? "max-w-5xl" : "max-w-3xl";

  return (
    <DemoTour search={search}>
      <header className="border-b border-stone-200 bg-white">
        <div
          className={`mx-auto flex ${width} flex-wrap items-baseline justify-between gap-4 px-5 sm:px-6 ${wide ? "py-2.5" : "py-3.5"}`}
        >
          <Link className="text-lg font-semibold" to="/">
            Second Thought
          </Link>
          <nav aria-label="Main" className="flex flex-wrap gap-4 text-sm">
            <Link to="/calibration">Calibration</Link>
            <Link to="/eval">Evaluation</Link>
            <Link to="/about">About</Link>
          </nav>
        </div>
      </header>
      <main
        className={`mx-auto ${width} px-5 sm:px-6 ${wide ? "py-3" : medium ? "py-5" : "py-10"}`}
      >
        {meta?.live_model_paused && (
          <p
            className="mb-3 rounded bg-amber-50 px-3 py-2 text-sm text-amber-950"
            role="status"
          >
            Live model paused — showing recorded responses
          </p>
        )}
        <Outlet />
      </main>
    </DemoTour>
  );
}
