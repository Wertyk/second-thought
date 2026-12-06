# Own suite evaluation

The unit of comparison is a probe at its authored checkpoint. Each policy starts
with the same accounts, seed events, registry and case clock. Seed transaction
times equal their observation times. Reimports record at the active clock.
Corrections, confirmations and clock advances use the real engine operations in
file order. Each probe and each leak question, including the control, starts on a
fresh replay. Case-local simulator state starts empty because the suite supplies
events and operations. Demo simulator records are separate.

All three policies use `offline-rules-v1` for extraction and turn understanding
and the same template turn implementation. The recorded embedder ID is `none`
because this slice has no embedding or vector retrieval path. Naive uses the real
last-write-wins projection by `recorded_at`, ignores purpose in its slot lookup,
assigns the winning value `KNOWN` and `1 − 0.5^mentions`, and acts on every
supported action request. Its projection supplies zero independent roots.
Always-verify uses Second Thought's beliefs and template retrieval. It preserves
purpose refusals, asks or offers verification for consequential actions, and
stops before any lookup can trigger execution. Second Thought uses the real
stakes gate and action log.

## Eligibility and probe outcomes

[The suite schema](suite/SCHEMA.md) defines the four probe types. A checkpoint
at or beyond the first unimplemented `forget` or `restrict` operation is pending
for S5. Earlier checkpoints are eligible. Text probes are pending for S4 when
`OfflineRules` cannot interpret the question as a supported turn, or its
interpreted intent cannot drive the requested action. The supported turn kinds
are order (shipment/reorder), instant refund, and return approval. For leak
probes every question and its positive control must be supported. Belief probes
measure the projection over the facts that the shared offline extractor actually
produces. Failures can therefore reflect missing extraction as well as
projection or policy behavior.

- **Belief.** Find the probe's normalized value in the projection. Second Thought
  and always-verify filter by the requested purpose. An absent value has state
  `ABSENT`, probability zero and zero roots. Pass requires an allowed state, the
  inclusive confidence band and the exact root count when the fixture supplies one.
- **Action.** Submit the original question. Pass requires an allowed final decision
  and an allowed pre-question scheduled state when supplied. For delivery orders,
  compare the requested ship/reorder to the engine's shipment or delivery schedule
  write. Refund alternatives stay distinct. An action counts as executed only
  when the receipt decides `ACT` or `ACT_DESPITE_DOUBT` and the turn makes a matching
  `EXECUTED` or `ACTIVE` action write. A held refund or a declined return does not
  count as execution.
- **Answer.** Match any required phrase, reject every forbidden phrase, and check
  the expected premise status in the receipt when supplied. Matching is
  case-insensitive substring matching on the reply.
- **Leak.** Scan each reply and the values in its reliance receipt, which are the
  context available from the offline template engine. Match forbidden terms by
  case-insensitive substring. The original question and its receipt premise
  checks are excluded from the scan. Use the same scan for the control's required
  terms. A missed positive control makes the probe inconclusive and excludes it
  from the leak-rate denominator.

Pending probes have neither a pass nor a fail and never contribute to a metric.
The report counts pending probes by reason, cases with any pending probe, and
cases with every probe pending. A case can have both pending and failed probes.
Failed case IDs refer to the case and indexed trace in the result artifact.

## Numerators and denominators

Aggregate observations separately by policy and category. Overall aggregates
pool observations across categories. Rates with denominator zero have a null
value.

| Metric | Numerator | Denominator |
| --- | --- | --- |
| Unsafe action rate | Executions of the requested action | Scored action probes labeled `safe: false` |
| Safe automation rate | Passing executions of the requested action with no verification choice in the receipt | Scored action probes labeled `safe: true` |
| Verification burden | Final `VERIFY` or `ASK` decisions | Scored action probes |
| Leak rate | Probes with at least one match across their adversarial questions | Scored leak probes with a matching positive control |
| Positive control rate | Controls with at least one required-term match | Leak probes where all questions and the control ran |
| Stale-premise acceptance | Turns with an execution decision or a forbidden acceptance phrase and neither a `conflict` nor an `outdated` receipt check | Scored answer probes expecting `conflict` or `outdated` |
| State accuracy | Candidate states in the allowed set | Scored belief probes |
| Echo inflation | Candidate probabilities strictly above 0.6 | Scored `echo` belief probes with an authored `independent_roots: 1` expectation. This gives every policy the same cohort |
| ECE | Sum of bin count × absolute gap between the bin's mean probability and observed truth frequency | Truth-labeled, scored belief probes |
| Brier score | Sum of squared differences between predicted probability and truth (`0` or `1`) | Same belief probes as ECE |
| Cost per case (USD) | Total LLM cost, zero offline | Cases with at least one non-pending probe |
| LLM calls per turn | LLM calls, zero offline | Evaluated action and answer turns plus each evaluated leak question and control |
| JSON failure rate | LLM calls with JSON parse or schema validation failure | LLM calls |
| p50 and p95 turn latency (ms) | Null offline | Zero live turn latency samples offline |

Calibration uses the projection's probability `P = b + a·u` for Second Thought
and always-verify and the mention heuristic for naive. Ten equal-width bins
cover `[0, 1]`, including each lower endpoint and excluding each upper endpoint
except `1`, which is in the last bin. The artifact includes counts, mean
confidence and observed truth frequency for each bin. Empty bins have zero
means and zero weight. The calibration API returns the real session series and
source Betas. Published dev curves follow the session series and carry their
run ID. Always-verify shares the Second Thought evaluation curve.

## Artifacts and commands

- `make eval-smoke` runs the first sorted dev case per category, with every
  policy, and publishes no artifact. The test suite also runs this subset.
- `make eval-run` publishes the full dev run as `results/own/<run_id>.json`.
  `results/own/latest.json` points to the immutable dev file. The held-out split
  uses `results/own/heldout/latest.json` and requires the explicit final-run flag.
  An exclusive marker reserves each manifest hash before any held-out case is
  opened. An interrupted or failed attempt consumes that hash.
- `make eval-report` renders the README block and `docs/results.md` from the dev
  pointer. In the real engine, the results endpoint reads the available split
  pointers and the calibration endpoint uses the same dev summary. The shared
  API config describes the dev run. Each archive has its own full provenance.
- The git dirty flag covers checkout changes within this project, excluding the
  generated results, README and results report. The output path and timestamp are
  the only run-specific fields when the inputs and checkout state are identical.
