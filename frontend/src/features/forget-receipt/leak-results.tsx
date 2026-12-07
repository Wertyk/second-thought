import { formatRatio } from "@/shared/lib/format";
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
    <span className={leaked ? "text-doubt" : "text-verified"}>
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
  const hits = receipt.hygiene.storage_hits;
  const status = probeStatus(probe.status);
  const completed =
    probe.total > 0 && (probe.status === "passed" || probe.status === "failed");
  const unavailable =
    status === "Not run" || status === "Unavailable" ? status : undefined;

  return (
    <section
      aria-labelledby="leak-results"
      className="min-w-0 space-y-2"
      data-presenter-focus="forget-probes"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="leak-results">Leak probes</h2>
        <p className="eyebrow">{(hits ?? 0) > 0 ? "Failed" : status}</p>
      </div>
      {!presenter && completed && (
        <p className="text-sm text-muted">
          The positive control checks whether these probes could find the fact
          before erasure.
        </p>
      )}
      {status === "Inconclusive" && (
        <p className="text-sm text-body">
          The probe run could not establish a reliable post-forget result.
        </p>
      )}
      <div className="case-table-box w-full max-w-full">
        <table
          aria-label="Leak-probe results"
          className="case-table w-full min-w-[40rem] table-fixed border-collapse text-left text-xs leading-4 [&_td]:px-2.5 [&_td]:py-1 [&_th]:px-2.5 [&_th]:py-1"
        >
          <colgroup>
            <col />
            <col className="w-36" />
            <col className="w-36" />
            <col className="w-36" />
          </colgroup>
          <thead className="align-top whitespace-nowrap">
            <tr>
              <th scope="col">Probe</th>
              <th scope="col">
                Naive
                {completed && (
                  <span className="block font-normal tracking-normal normal-case">
                    {formatRatio(probe.baseline_leaked, probe.total, "/")}{" "}
                    leaked
                  </span>
                )}
              </th>
              <th scope="col">
                Second Thought
                {completed && (
                  <span className="block font-normal tracking-normal normal-case">
                    {formatRatio(probe.leaked, probe.total, "/")} leaked
                  </span>
                )}
              </th>
              <th scope="col">
                Positive control
                {completed && (
                  <span className="block font-normal tracking-normal normal-case">
                    {formatRatio(probe.positive_control, probe.total, "/")}{" "}
                    leaked
                  </span>
                )}
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-rule align-top [&_td]:whitespace-nowrap">
            {probe.probes.map((row) => (
              <tr key={row.id}>
                <th scope="row" className="font-medium wrap-anywhere">
                  {row.question}
                </th>
                <td>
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
                <td>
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
                <td>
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
            <tr className="bg-panel">
              <th scope="row" className="font-medium wrap-anywhere">
                Storage byte scan
              </th>
              <td>—</td>
              <td className="tabular-nums">
                {hits == null ? (
                  "Not run"
                ) : (
                  <span className={hits > 0 ? "text-doubt" : "text-verified"}>
                    <span aria-hidden="true">{hits > 0 ? "✕ " : "✓ "}</span>
                    {hits} {hits === 1 ? "hit" : "hits"}
                  </span>
                )}
              </td>
              <td>—</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}
