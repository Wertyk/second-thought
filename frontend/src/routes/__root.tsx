import { createRootRoute, Link, Outlet } from "@tanstack/react-router";

export const Route = createRootRoute({
  component: Layout,
  notFoundComponent: () => <h1>Page not found</h1>,
});

function Layout() {
  return (
    <>
      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex max-w-3xl flex-wrap items-baseline justify-between gap-4 px-6 py-5">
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
      <main className="mx-auto max-w-3xl px-6 py-10">
        <Outlet />
      </main>
    </>
  );
}
