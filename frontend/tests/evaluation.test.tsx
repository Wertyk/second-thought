// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { EvaluationResults } from "@/features/evaluation/evaluation-results";
import type { components } from "@/shared/api/schema";

type Schema = components["schemas"];
const metric: Schema["EvalMetric"] = {
  category: "overall",
  name: "leak_rate",
  policy: "second-thought",
  numerator: 1,
  denominator: 8,
};
const data: Schema["EvalResultsResponse"] = {
  synthetic: true,
  config: {
    model: "synthetic-model",
    embedder: "synthetic-embedder",
    mode: "offline",
    git_sha: "abcdef",
    seed: 42,
    recorded_at: "2026-12-06T06:00:00Z",
  },
  suites: [
    {
      name: "own",
      split: "dev",
      metrics: [
        metric,
        { ...metric, policy: "naive", numerator: 0, denominator: 0 },
        {
          ...metric,
          name: "positive_control_rate",
          numerator: 8,
          denominator: 9,
        },
      ],
      measurements: [
        {
          name: "brier",
          category: "overall",
          policy: "second-thought",
          numerator: 0.75,
          denominator: 6,
          value: 0.125,
        },
        {
          name: "ece",
          category: "overall",
          policy: "second-thought",
          numerator: 1.5,
          denominator: 6,
          value: 0.25,
        },
        {
          name: "inconclusive_probes",
          category: "overall",
          policy: "second-thought",
          numerator: 1,
          denominator: 0,
          value: 1,
        },
      ],
      limitations: ["naive has 3 pending probes · pending checkpoint (3)."],
      failing_case_ids: ["synthetic-case-01"],
    },
    {
      name: "own",
      split: "Held-out original",
      metrics: [{ ...metric, numerator: 0, denominator: 2 }],
      limitations: [],
      failing_case_ids: [],
    },
    {
      name: "own",
      split: "Held-out rescored",
      metrics: [{ ...metric, numerator: 1, denominator: 2 }],
      limitations: [],
      failing_case_ids: [],
    },
  ],
};

afterEach(cleanup);

test("shows evaluation ratios, measurements, pending probes and held-out results separately", () => {
  render(<EvaluationResults data={data} />);
  const dev = within(
    screen.getByRole("table", { name: "Development metrics" }),
  );
  for (const value of ["12.5%", "1 / 8", "Not measured", "0.125", "0.75 / 6"]) {
    expect(dev.getByText(value, { exact: true })).toBeDefined();
  }
  expect(dev.queryByText("0 / 0")).toBeNull();
  const names = dev.getAllByRole("rowheader").map((row) => row.textContent);
  expect(names).toEqual([
    "Leak rate",
    "Positive control rate",
    "Inconclusive probes",
    "ECE",
    "Brier",
  ]);
  const original = within(
    screen.getByRole("table", { name: "Held-out original metrics" }),
  );
  const rescored = within(
    screen.getByRole("table", { name: "Held-out rescored metrics" }),
  );
  expect(original.getByText("0 / 2")).toBeDefined();
  expect(rescored.getByText("1 / 2")).toBeDefined();
  expect(screen.getByText(/3 pending probes/)).toBeDefined();
  expect(screen.getByText("synthetic-case-01")).toBeDefined();
  const config = within(
    screen.getByRole("region", { name: "Run configuration" }),
  );
  for (const value of [
    "abcdef",
    "offline",
    "synthetic-model",
    "synthetic-embedder",
    "2026-12-06T06:00:00Z",
  ]) {
    expect(config.getByText(value)).toBeDefined();
  }
});

test("renders the ECE row with a four-decimal numerator", () => {
  const [dev] = data.suites;
  if (!dev) throw new Error("Missing evaluation fixture");
  render(
    <EvaluationResults
      data={{
        ...data,
        suites: [
          {
            ...dev,
            measurements: [
              {
                name: "ece",
                category: "overall",
                policy: "second-thought",
                numerator: 9.153100977594846,
                denominator: 58,
                value: 0.1578120858206008,
              },
            ],
          },
        ],
      }}
    />,
  );
  const table = within(
    screen.getByRole("table", { name: "Development metrics" }),
  );
  const ece = within(table.getByRole("row", { name: /^ECE\b/ }));
  expect(ece.getByText("9.1531 / 58", { exact: true })).toBeDefined();
});

test("switches suites and calls out preliminary or missing runs", () => {
  render(<EvaluationResults data={data} />);
  fireEvent.mouseDown(screen.getByRole("tab", { name: "ForgetEval" }), {
    button: 0,
  });
  expect(screen.getByText("Results are preliminary.")).toBeDefined();
  expect(
    screen.getByText("No development results published yet."),
  ).toBeDefined();
  expect(
    screen.queryByRole("table", { name: "Development metrics" }),
  ).toBeNull();
});

test("displays the run configuration for each suite and split beside its metrics", () => {
  const dev = data.suites[0];
  const heldout = data.suites[1];
  if (!dev || !heldout) throw new Error("Missing evaluation fixture");
  render(
    <EvaluationResults
      data={{
        ...data,
        suites: [
          { ...dev, config: { ...data.config, model: "dev-model", seed: 1 } },
          {
            ...heldout,
            config: { ...data.config, model: "heldout-model", seed: 2 },
          },
          {
            ...dev,
            name: "MEME",
            config: {
              ...data.config,
              model: "transcript-model",
              seed: 7,
              mode: "live",
            },
          },
        ],
      }}
    />,
  );
  const run = (split: string) =>
    within(
      within(screen.getByRole("region", { name: split })).getByRole("region", {
        name: "Run configuration",
      }),
    );
  expect(run("Development").getByText("dev-model")).toBeDefined();
  expect(run("Held-out original").getByText("heldout-model")).toBeDefined();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "MEME" }), { button: 0 });
  expect(run("Development").getByText("transcript-model")).toBeDefined();
  expect(run("Development").getByText("7")).toBeDefined();
  expect(run("Development").getByText("live")).toBeDefined();
  expect(screen.queryByText("dev-model")).toBeNull();
});
