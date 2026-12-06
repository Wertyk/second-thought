import {
  createRootRoute,
  Link,
  Outlet,
  useMatchRoute,
} from "@tanstack/react-router";

export const Route = createRootRoute({
  component: Layout,
  notFoundComponent: () => <h1>Page not found</h1>,
});

function Layout() {
  const matchRoute = useMatchRoute();
  const wide =
    matchRoute({ to: "/c/$customer" }) ||
    matchRoute({ to: "/graph/$customer" });
  const inspector = matchRoute({ to: "/me/$customer" });
  const width = wide ? "max-w-[90rem]" : inspector ? "max-w-5xl" : "max-w-3xl";

  return (
    <>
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
        className={`mx-auto ${width} px-5 sm:px-6 ${wide ? "py-3" : inspector ? "py-5" : "py-10"}`}
      >
        <Outlet />
      </main>
    </>
  );
}
