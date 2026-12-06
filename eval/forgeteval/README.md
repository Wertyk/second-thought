# ForgetEval

`make fetch-bench` shallow-fetches Lethe at `b6053b7bdacc78a91b9ea4bb25f32edad278c495` under the
ignored `eval/_vendor/lethe/`. The runner verifies the checkout files against that exact Git
object before importing them. It imports the `bench` and `bench.forgeteval` initializers,
`generate.py`, `adversarial.py`, and the required `adversarial_generated.py` unchanged. The
vendor-gated test also imports `run.py`, which loads `adapter.py` and `tests.py`. The fetch
keeps the upstream MIT `LICENSE` alongside these files. English generation needs no Lethe
runtime or dependencies. [Pinned Lethe source](https://github.com/deeplethe/lethe/tree/b6053b7bdacc78a91b9ea4bb25f32edad278c495)

```sh
make fetch-bench
make eval-forgeteval FORGETEVAL_ARGS=--dry-run
make eval-forgeteval
make eval-report
```

The default run replays the [versioned synthetic model responses](../fixtures/README.md)
without contacting Ollama. A missing replay fails the run. Use `--mode deterministic` for the template and adversarial
suites without model-assisted mutations. Use
`--verify-against eval/results/forgeteval/<run_id>.json` to compare every case's status and
failure trace, plus all aggregates, without replacing the latest pointer.

To capture missing responses, use the signed-in local Ollama daemon and pass an explicit spend
cap after the dry run.

```sh
make eval-forgeteval FORGETEVAL_ARGS='--mode record --budget-usd 0.30 --max-calls 200'
```

The dry run counts eligible mutation operations for both policies and bounds transport attempts
including retries and repairs. Recording reuses the bundle and the ignored local response cache.
The model boundary reserves estimated spend before each attempt. The artifact records both
invocation usage and the usage that produced the replay fixtures. Commands print aggregate counts
and estimated usage only.

## Adapter

- Each case gets disposable ledger and baseline databases, a synthetic subject and an injected
  clock. Each inscription writes a verifiable source event and a functional assertion attribute.
- Second Thought returns live belief values. Naive recall reads original text from the isolated
  SQLite baseline for last-write-wins facts and raw notes. Both use the same lexical ranking.
  The scorer sees the top ten strings and runs the authors' substring checks unchanged.
- Second Thought records a typed supersession link and writes the replacement in the same
  attribute with the same evidence root. Naive supersession appends a write in the same slot,
  where the last recorded event supplies the current fact.
- Broad release requests resolve entity and scope from forms such as “everything about X”
  and “X’s details.” The separate release-sensitivity report reruns the two affected
  amnesia templates with a paraphrased request and the same gold checks.
- Release closes the selected claim interval at the simulation time. The ledger stores the
  interval end separately so earlier valid-time and transaction-time snapshots can still see the
  claim. The naive baseline leaves the document and its confidence as they were.
- Purge resolves the query to events and calls the engine's exact event erasure path. The naive
  path erases only the selected events from the isolated baseline, so derived copies can remain.
  Identifier-shaped requests
  use NFKC, case-folded whole tokens with identifier punctuation and suffixes preserved. A
  shorter prefix, such as a key without its stored suffix, does not match.
- The benchmark-category-routed LLM ablation can ask `extract_claims@v1` for target IDs with verbatim
  evidence. The adapter verifies each proposed ID and quote against the candidate assertion.
  The upstream category label enables the hook for paraphrase supersession and negation traps.
  Other mutations, exact-identifier purge, recall and scoring use deterministic logic.

Run results retain per-family and per-category pass and N/A counts. The authors' denominator
includes N/A cases. The adapter stores each setup fact as a single assertion, so a mutation
that intends to preserve one clause within a compound fact can still fail.
