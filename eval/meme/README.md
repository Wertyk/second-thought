# MEME nofiller evaluation

`make fetch-bench` shallow-fetches the pinned MIT source and verifies the CC BY
4.0 nofiller data against the SHA-256 pinned in `inputs.py` and `fetch.sh`.
Fetched sources and dataset files live under `eval/_vendor/`. The upstream
CLI has a fixed agent list that excludes Second Thought. It accepts a
configured answer client through `run_episode`. The project runner supplies
its own agent selection and checkpoint construction, receipt and raw-turn
retrieval, answer and judge transport, and trial pairing and reporting with
the pinned judge templates. A vendor-gated test exercises the unmodified
`run_episode` with both project memory policies and a synthetic answer client.

## Matched-input comparisons

The sample draws 15 personal-life (`pl`) and 15 software-project (`sw`)
episodes from domain-sorted IDs with one RNG seeded with 7. It scores every
Cascade, Absence, Deletion, and Exact Recall question in those episodes.
The unit is a post-change question. Some episodes have multiple Cascade or
Absence questions. Both runs use the same episode IDs.

The headline run gives both policies the same raw transcripts in transcript
order. Raw-vector indexes individual user and assistant turns. Second Thought
extracts open-world `entity_fact.<relation>` slots through
`extract_claims_open_world@v1`. When the extraction flags a dependency turn,
`propose_open_world_edges@v1` proposes dependencies and conditional replacements.
The extractor sees only the current transcript and prior quote-backed slot
values. Post-checks require exact user-turn quotes and verbatim asserted or
replacement values. Dependencies need known endpoints and an acyclic graph.
Declared replacements stay conditional until their direct prerequisite changes
and the ledger invalidates the dependent slot.

The adapter builds each checkpoint with an isolated ledger and the slot
schema inferred from that checkpoint's session prefix. It replays every turn
and attaches only the facts available when their source turn arrives. Edges
are installed for the checkpoint replay, so the topology is scoped to the
prefix rather than versioned turn by turn. Stale receipts omit the old value.
An explicit deletion request calls the engine's fact-forget method. The
receipt renderer omits erased slots. Later explicit retellings of a
tombstoned slot go to the engine's consent queue. Deletion traces record the
receipt and erasure counts, screened retellings, and any visibility issues.
The raw-vector policy keeps its original retrieval and scoring behavior.

The oracle-ingestion ablation gives both policies the same raw turns and
MEME's conveyed per-session gold annotations. Second Thought consumes them as
structured claims and dependencies. Raw-vector indexes the same annotations
as textual notes attached to the annotated turns. This ablation measures
reasoning with supplied structure. The first, asymmetric comparison is kept
as a historical artifact marked `legacy_asymmetric`. The report uses the
matched-input runs.

Both policies use the same local `nomic-embed-text:v1.5` vector space and select
eight documents by cosine similarity, with chronology preserved for raw
turns and annotation notes. An embedding identity mismatch falls back to one
hashing space for the episode. Both policies use the same model and answer
prompt, including its JSON response wrapper. The result traces carry the
answer verdicts and extraction counts.

## Judge and scoring

DeepSeek substitutes for GPT-4o on the published audit and answer checks.
The MIT judge prompt templates are byte-identical to the pinned source.
The audit recovers the original scoring inputs for Absence, Deletion, and
Aggregation from the episode questions where these differ from the displayed
audit gold. Two rows for an Absence question absent from the pinned question
list use the previous value quoted in the audit's gold. ER uses the upstream
case- and whitespace-insensitive substring check. The audit compares binary
labels with the human reference and with the published GPT-4o labels. When the
completed substitute audit falls below 90% agreement with humans, the runner
also reports the conservative deterministic Absence and Deletion overrides
and uses them for post-change scoring.

For the dependency and deletion tasks, a real pass requires a passing before
answer for the same task and entity. A passing after answer paired with a
failing before answer is a trivial pass. Missing required verdicts are
pending and excluded from scored denominators. ER uses a single after answer
and treats every pass as real.

## Run and replay

```sh
make fetch-bench
make eval-meme MEME_ARGS='--mode replay --ingestion transcript'
make eval-meme MEME_ARGS='--mode replay --ingestion oracle'
make eval-report
```

Replay reads the [versioned v1 bundles](../fixtures/README.md) for all chat
responses and embeddings. It checks full ingestion and judge-audit coverage
and compares every trial classification with the pinned publication for that
ingestion mode before updating its pointer. A missing fixture, incomplete
trial or changed classification fails. Add `--verify` to check without
publishing. `--dry-run` reports estimated requests and known fixture misses.
Live and offline experiments can exercise the runner. Publication requires
the complete strict replay. Live attempts require an explicit budget and
append responses under the ignored `eval/_vendor/meme-replay/` cache.

The headline writes to `eval/results/meme/` and the ablation writes to
`eval/results/meme/oracle/`. Each has its own `latest.json`. Artifacts include
the ingestion mode, trial traces, coverage counts, and chat usage. Usage covers
outbound attempts, tokens reported by the model boundary, replay hits, and
estimated USD. Embedding batches run locally and are outside chat usage.
