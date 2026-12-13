import { useQuery } from "@tanstack/react-query";
import {
  createRootRoute,
  Link,
  Outlet,
  retainSearchParams,
} from "@tanstack/react-router";
import { JudgeSession } from "@/features/judge/judge-session";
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

  return (
    <DemoTour search={search}>
      <header className="border-b border-ink bg-ground">
        <div className="case-shell flex flex-wrap items-center justify-between gap-x-8 gap-y-1 py-2">
          <Link
            className="inline-flex min-h-11 items-center gap-2 font-display text-2xl font-medium text-ink"
            to="/"
          >
            <span aria-hidden="true" className="size-2.5 bg-verified" />
            Second Thought
          </Link>
          <nav aria-label="Main" className="flex flex-wrap gap-x-5 gap-y-1">
            {(
              [
                ["/calibration", "Calibration"],
                ["/eval", "Evaluation"],
                ["/about", "About"],
              ] as const
            ).map(([to, label]) => (
              <Link
                key={to}
                to={to}
                className="inline-flex min-h-11 items-center border-b-2 border-transparent text-sm font-medium text-muted hover:text-ink aria-[current=page]:border-verified aria-[current=page]:text-ink"
              >
                {label}
              </Link>
            ))}
          </nav>
          {meta?.judge_sign_in_available && (
            <JudgeSession signedIn={meta.is_judge === true} />
          )}
        </div>
      </header>
      <main className="case-shell py-6 sm:py-9">
        {meta?.live_model_paused && !meta.judge_sign_in_available && (
          <p
            className="mb-4 border border-rule-strong bg-highlighter px-3 py-2 text-sm text-ink"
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
