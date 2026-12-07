import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/about")({ component: About });

const paths = [
  {
    id: "writing",
    title: "Writing evidence",
    description:
      "An incoming event is stored in the encrypted event ledger. The system extracts claims, traces their roots, and projects beliefs from independent roots. It marks dependents stale and pauses unsafe actions when evidence changes.",
    steps: [
      ["An event arrives", "Record the channel, speaker and verification."],
      [
        "Encrypted event ledger",
        "Seal the payload and keep observation and record time apart.",
      ],
      ["Extract claims", "Validate the claims against the event."],
      ["Trace the roots", "Copies inherit the source they repeat."],
      [
        "Project beliefs",
        "Use independent evidence, mark dependents stale and pause unsafe actions.",
      ],
    ],
  },
  {
    id: "retrieving",
    title: "Retrieving memory",
    description:
      "The message and its purpose guide retrieval of candidate beliefs. The system excludes forgotten and restricted evidence, evaluates the action against the remaining evidence, then acts, asks, verifies, or refuses. It records a reliance receipt.",
    steps: [
      ["Understand the turn", "Identify the intended action and its purpose."],
      [
        "Exclude forgotten and restricted evidence",
        "Keep only in-scope, eligible evidence.",
      ],
      [
        "Retrieve candidate beliefs",
        "Combine full-text search and local vector search.",
      ],
      [
        "Check the premises and stakes",
        "Decide whether to act, ask, verify, escalate or refuse.",
      ],
      [
        "Record a reliance receipt",
        "Show the evidence used and what could change the decision.",
      ],
    ],
  },
  {
    id: "forgetting",
    title: "Forgetting memory",
    description:
      "A forgetting request starts with a preview of the affected records and actions. After confirmation, the system destroys keys, removes derived data, rebuilds search, and recomputes beliefs. It runs leak probes and issues a signed forget receipt.",
    steps: [
      [
        "Preview and confirm",
        "Show affected records and actions before erasure.",
      ],
      [
        "Capture a positive control",
        "Check whether applicable probes can find the fact before erasure.",
      ],
      [
        "Shred and cascade",
        "Destroy keys, remove derived records and rebuild search.",
      ],
      ["Probe again", "Check for leaks through the agent and scan storage."],
      [
        "Issue a signed forget receipt",
        "Record what was erased and use a tombstone to guard against re-import.",
      ],
    ],
  },
] as const;

function About() {
  return (
    <div className="space-y-7">
      <header className="space-y-3">
        <h1>About</h1>
        <p className="max-w-3xl font-display text-3xl text-ink">
          Memory is a ledger of evidence.
        </p>
        <p className="max-w-3xl">
          The language model proposes structure and writes the words. The engine
          estimates confidence from evidence and decides when to act.
        </p>
      </header>

      {paths.map(({ id, title, description, steps }) => (
        <section
          key={id}
          aria-labelledby={id}
          aria-describedby={`${id}-description`}
          className="space-y-3 border-t border-ink pt-4"
        >
          <h2 id={id}>{title}</h2>
          <p id={`${id}-description`} className="sr-only">
            {description}
          </p>
          <ol className="grid gap-px border border-rule-strong bg-rule-strong md:grid-cols-5">
            {steps.map(([step, detail]) => (
              <li key={step} className="min-w-0 space-y-2 bg-panel p-4">
                <h3 className="font-sans text-sm font-semibold">{step}</h3>
                <p className="text-sm">{detail}</p>
              </li>
            ))}
          </ol>
        </section>
      ))}

      <section
        aria-label="Project credits"
        className="grid gap-3 border-t border-ink pt-4 md:grid-cols-2"
      >
        <div className="case-panel space-y-2 p-4">
          <h2 className="text-2xl">Built with</h2>
          <p className="text-sm">
            Python, FastAPI, SQLite, React, Vite and TanStack. DeepSeek through
            Ollama Cloud proposes language and structure. Local embeddings power
            vector search.
          </p>
        </div>
        <div className="case-panel space-y-2 p-4">
          <h2 className="text-2xl">Credits</h2>
          <p className="text-sm">
            MEME benchmark data (CC BY 4.0), ForgetEval from Lethe (MIT), and
            <a href="/licenses/newsreader.txt">Newsreader</a>,{" "}
            <a href="/licenses/inter.txt">Inter</a> and{" "}
            <a href="/licenses/jetbrains-mono.txt">JetBrains Mono</a> (SIL Open
            Font License 1.1).
          </p>
        </div>
      </section>
    </div>
  );
}
