import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useId, useState } from "react";

export const Route = createFileRoute("/about")({
  component: About,
});

const diagrams = [
  {
    title: "Writing evidence",
    description:
      "An incoming event is stored in the encrypted event ledger. The system extracts claims, traces their roots, and projects beliefs from independent roots. It marks dependents stale and pauses unsafe actions when evidence changes.",
    source: `flowchart TB
      Event["Incoming event"] --> Ledger["Encrypted event ledger"]
      Ledger --> Claims["Extract claims and trace their roots"]
      Claims --> Beliefs["Project beliefs from independent roots"]
      Beliefs --> Cascade["Mark dependents stale and pause unsafe actions"]`,
  },
  {
    title: "Retrieving memory",
    description:
      "The message and its purpose guide retrieval of candidate beliefs. The system excludes forgotten and restricted evidence, evaluates the action against the remaining evidence, then acts, asks, verifies, or refuses. It records a reliance receipt.",
    source: `flowchart TB
      Turn["Message and purpose"] --> Retrieve["Retrieve candidate beliefs"]
      Retrieve --> Filter["Exclude forgotten and restricted evidence"]
      Filter --> Gate["Evaluate the action against the evidence"]
      Gate --> Act["Act, ask, verify, or refuse"]
      Gate --> Receipt["Record a reliance receipt"]`,
  },
  {
    title: "Forgetting memory",
    description:
      "A forgetting request starts with a preview of the affected records and actions. After confirmation, the system destroys keys, removes derived data, rebuilds search, and recomputes beliefs. It runs leak probes and issues a signed forget receipt.",
    source: `flowchart TB
      Request["Forgetting request"] --> Preview["Preview affected records and actions"]
      Preview --> Confirm["Visitor confirms"]
      Confirm --> Erase["Destroy keys and remove derived data"]
      Erase --> Repair["Rebuild search and recompute beliefs"]
      Repair --> Probe["Run leak probes"]
      Probe --> Signed["Issue a signed forget receipt"]`,
  },
];

function ArchitectureDiagram({
  title,
  description,
  source,
}: (typeof diagrams)[number]) {
  const id = useId();
  const [svg, setSvg] = useState<string>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    async function renderDiagram() {
      const { default: mermaid } = await import("mermaid");
      if (!active) return;
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        htmlLabels: false,
        suppressErrorRendering: true,
        theme: "neutral",
      });
      const output = await mermaid.render(
        `architecture-${id.replaceAll(/[^a-zA-Z0-9_-]/g, "")}`,
        source,
      );
      if (active) setSvg(output.svg);
    }
    void renderDiagram().catch(() => {
      if (active) setFailed(true);
    });
    return () => {
      active = false;
    };
  }, [id, source]);

  return (
    <figure
      aria-labelledby={id}
      aria-describedby={`${id}-description`}
      className="space-y-2 rounded-lg border border-stone-200 bg-white p-3"
    >
      <figcaption className="space-y-1">
        <h2 id={id}>{title}</h2>
        <p id={`${id}-description`} className="text-sm text-stone-700">
          {description}
        </p>
      </figcaption>
      {svg ? (
        <div
          aria-hidden="true"
          className="flex justify-center overflow-x-auto"
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      ) : (
        <p role="status" className="text-sm text-stone-600">
          {failed ? "Diagram unavailable." : "Loading diagram…"}
        </p>
      )}
    </figure>
  );
}

function About() {
  return (
    <div className="space-y-4">
      <h1>About</h1>
      {diagrams.map((diagram) => (
        <ArchitectureDiagram key={diagram.title} {...diagram} />
      ))}
    </div>
  );
}
