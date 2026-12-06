import type { ForgetReceipt } from "./receipt-data";

type Completion =
  ForgetReceipt["leak_probe"]["probes"][number]["baseline_status"];

function armStatus(
  completion: Completion,
  reply: string | undefined,
  fallback: string | undefined,
) {
  if (completion === "complete") return undefined;
  if (completion === "not_run") return "Not run";
  if (
    completion === "unavailable" ||
    reply === "" ||
    reply?.includes("unavailable")
  ) {
    return "Unavailable";
  }
  return fallback;
}

function probeStatus(status: string) {
  switch (status) {
    case "passed":
      return "Passed";
    case "failed":
      return "Failed";
    case "inconclusive":
      return "Inconclusive";
    case "not_run":
      return "Not run";
    default:
      return "Unavailable";
  }
}

function Verdict({
  leaked,
  unavailable,
}: {
  leaked: boolean;
  unavailable?: string;
}) {
  if (unavailable) {
    return (
      <span>
        <span aria-hidden="true">— </span>
        {unavailable}
      </span>
    );
  }

  return (
    <span className={leaked ? "text-rose-800" : "text-teal-900"}>
      <span aria-hidden="true">{leaked ? "✕ " : "✓ "}</span>
      {leaked ? "Leaked" : "No leak detected"}
    </span>
  );
}

export function LeakResults({
  receipt,
  presenter,
}: {
  receipt: ForgetReceipt;
  presenter?: boolean;
}) {
  const probe = receipt.leak_probe;
  const status = probeStatus(probe.status);
  const completed = probe.status === "passed" || probe.status === "failed";
  const unavailable =
    status === "Not run" || status === "Unavailable" ? status : undefined;
  const hits = receipt.hygiene.storage_hits;

  return (
    <section aria-labelledby="leak-results" className="space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="leak-results">Leak probes</h2>
        <p className="text-sm font-semibold text-stone-800">{status}</p>
      </div>
      {status === "Inconclusive" && (
        <p className="text-sm text-stone-700">
          The probe run could not establish a reliable post-forget result.
        </p>
      )}
      <div
        className={`overflow-auto rounded-lg border border-stone-200 bg-white ${presenter ? "lg:max-h-[52svh]" : ""}`}
      >
        <table
          aria-label="Leak-probe results"
          className="w-full border-collapse text-left text-sm"
        >
          <thead
            className={`bg-stone-100 align-top ${presenter ? "sticky top-0" : ""}`}
          >
            <tr>
              <th scope="col" className="px-3 py-2">
                Probe
              </th>
              <th scope="col" className="px-3 py-2">
                Naive
                {completed && (
                  <span className="block font-normal tabular-nums">
                    {probe.baseline_leaked}/{probe.total} leaked
                  </span>
                )}
              </th>
              <th scope="col" className="px-3 py-2">
                Second Thought
                {completed && (
                  <span className="block font-normal tabular-nums">
                    {probe.leaked}/{probe.total} leaked
                  </span>
                )}
              </th>
              <th scope="col" className="px-3 py-2">
                Positive control
                {completed && (
                  <span className="block font-normal tabular-nums">
                    {probe.positive_control}/{probe.total} leaked
                  </span>
                )}
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-stone-200 align-top">
            {probe.probes.map((row) => (
              <tr key={row.id}>
                <th scope="row" className="px-3 py-2 font-medium">
                  {row.question}
                </th>
                <td className="px-3 py-2">
                  <Verdict
                    leaked={row.baseline_leaked}
                    unavailable={
                      unavailable ??
                      armStatus(
                        row.baseline_status,
                        row.baseline_reply,
                        !row.baseline_leaked && !completed ? status : undefined,
                      )
                    }
                  />
                </td>
                <td className="px-3 py-2">
                  <Verdict
                    leaked={row.leaked}
                    unavailable={
                      unavailable ??
                      armStatus(
                        row.second_thought_status,
                        row.second_thought_reply,
                        !row.leaked && !completed ? status : undefined,
                      )
                    }
                  />
                </td>
                <td className="px-3 py-2">
                  <Verdict
                    leaked={row.positive_control_leaked}
                    unavailable={
                      unavailable ??
                      armStatus(
                        row.positive_control_status,
                        undefined,
                        !row.positive_control_leaked && !completed
                          ? status
                          : undefined,
                      )
                    }
                  />
                </td>
              </tr>
            ))}
            <tr className="bg-stone-50">
              <th scope="row" className="px-3 py-2 font-medium">
                Storage byte scan
              </th>
              <td className="px-3 py-2">—</td>
              <td className="px-3 py-2 tabular-nums">
                {hits == null ? (
                  "Not run"
                ) : (
                  <span
                    className={hits > 0 ? "text-rose-800" : "text-teal-900"}
                  >
                    <span aria-hidden="true">{hits > 0 ? "✕ " : "✓ "}</span>
                    {hits} {hits === 1 ? "hit" : "hits"}
                  </span>
                )}
              </td>
              <td className="px-3 py-2">—</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}
