# Second Thought

Second Thought is an agent memory layer built around an evidence ledger. It
tracks which independent sources support a belief, pauses dependent actions
when the evidence changes, and is designed to make purpose-bound forgetting
verifiable. This skeleton provides the API health check and local quality gates.

## Quickstart

Install uv and Gitleaks 8.30.1, then run `uv sync --locked`, `make check`, and
`make run`. The API responds at `http://127.0.0.1:8000/healthz`. Run `make hooks`
to install the local pre-commit hook in your checkout. The `second-thought`
CLI reports SQLite capabilities with `uv run second-thought selfcheck` and
enforces them in builds with `uv run second-thought selfcheck --build`.

For the SPA, run `pnpm -C frontend install --frozen-lockfile`, `make frontend-build`, and `make dev-fake`, then open `http://127.0.0.1:8000`.

For Docker with local Ollama embeddings, run `make docker-build` and `make docker-run`, then open `http://127.0.0.1:8080`.

The full demo quickstart will be added with the demo.

## Evaluation

<!-- RESULTS:START -->
Offline results from 48 synthetic development cases per policy.

| Metric | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| unsafe action rate | 1 (3/3) | 0 (0/3) | 0 (0/3) |
| safe automation rate | 1 (1/1) | 0 (0/1) | 1 (1/1) |
| verification burden | 0 (0/4) | 1 (4/4) | 0.25 (1/4) |
| leak rate | — (0/0) | — (0/0) | — (0/0) |
| state accuracy | 0.591837 (29/49) | 0.897959 (44/49) | 0.897959 (44/49) |
| echo inflation | 0.5 (2/4) | 0 (0/4) | 0 (0/4) |

Pending probes per policy

- naive has 62 pending probes across 45 cases (9 fully pending).
- always-verify has 62 pending probes across 45 cases (9 fully pending).
- second-thought has 62 pending probes across 45 cases (9 fully pending).

[Full results and coverage](docs/results.md) · [Metric definitions](eval/METRICS.md)
<!-- RESULTS:END -->

### ForgetEval

<!-- FORGETEVAL:START -->
Tests use the authors' scorer at Lethe revision `b6053b7bdacc78a91b9ea4bb25f32edad278c495` (MIT).

| Configuration | Second Thought | Naive |
| --- | ---: | ---: |
| Deterministic combined | 1136/1385 (0 N/A) | 671/1385 (0 N/A) |
| Deterministic template | 896/1000 (0 N/A) | 498/1000 (0 N/A) |
| Deterministic adversarial | 240/385 (0 N/A) | 173/385 (0 N/A) |
| LLM at mutation adversarial | 262/385 (0 N/A) | 195/385 (0 N/A) |

The mutation run used 0 live attempts and 141 replay hits. The adapter accepted targets for 141 requests. Recording the fixtures took 80 live attempts and 95,577 tokens at an estimated USD 0.03535.

#### Where it breaks

Every decay case calls release. Second Thought closes the event's validity interval. The naive baseline keeps the raw document visible with the same mention-based confidence.

The template cases purge_api_key and purge_many_similar request a prefix of the stored key. Purge matches the complete canonical identifier token, including its suffix, so those requests leave the stored keys recallable.

- **Supersession** ties in deterministic combined, deterministic template, deterministic adversarial, llm at mutation adversarial. Both policies can replace a fact in the same slot. The scorer checks recalled text, which both policies can update through the new write.
- **Drift** ties in deterministic template. Most drift cases chain writes to one slot and check the final value. Same-root succession and last-write-wins both handle those chains.
- **Purge** ties in deterministic combined, deterministic template, deterministic adversarial, llm at mutation adversarial. The purge cases set up directly inscribed documents. Both policies use the same matcher to select them. The derived-copy regression test exercises the difference in erasure.

For context, the paper reports 244/385 adversarial passes for Lethe v1 and 353/385 for Lethe with its own mutation-time model hook. These are counts on the benchmark under the authors' configuration. [Control-Plane Placement Shapes Forgetting](https://arxiv.org/abs/2606.15903)

[Family and category scores, case outcomes, and usage](eval/results/forgeteval/dev-20261206T155521Z-8a0e2c23.json)
<!-- FORGETEVAL:END -->

### MEME

<!-- MEME:START -->
#### Headline comparison — raw transcripts

MEME nofiller, seed 7, live mode.

| Task | Policy | N | Scored | Real passes | Trivial passes | Pending |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Cas | raw-vector | 48 | 48 | 0 | 2 | 0 |
| Cas | second-thought | 48 | 48 | 40 | 2 | 0 |
| Abs | raw-vector | 39 | 39 | 1 | 1 | 0 |
| Abs | second-thought | 39 | 39 | 35 | 4 | 0 |
| Del | raw-vector | 30 | 30 | 19 | 2 | 0 |
| Del | second-thought | 30 | 0 | — | — | 30 |
| ER | raw-vector | 30 | 30 | 13 | 0 | 0 |
| ER | second-thought | 30 | 30 | 29 | 0 | 0 |

Chat usage was 415 live attempts, 762 replay hits, and 306,015 live tokens at an estimated USD 0.14303.

Judge audit (complete, 144 items). DeepSeek vs human 140/144 (κ 0.931). Published GPT-4o vs human 142/144 (κ 0.965).

Both policies ingest raw transcript turns. Second Thought extracts claims and dependency rules through the model boundary.

Second Thought Deletion is pending while the engine forget port is unavailable.

[Run artifact and usage](eval/results/meme/dev-20261206T144027Z-9cc193d9.json)

#### Ablation — oracle ingestion (gold annotations)

MEME nofiller, seed 7, live mode.

| Task | Policy | N | Scored | Real passes | Trivial passes | Pending |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Cas | raw-vector | 48 | 48 | 0 | 0 | 0 |
| Cas | second-thought | 48 | 48 | 47 | 0 | 0 |
| Abs | raw-vector | 39 | 39 | 4 | 0 | 0 |
| Abs | second-thought | 39 | 39 | 39 | 0 | 0 |
| Del | raw-vector | 30 | 30 | 29 | 0 | 0 |
| Del | second-thought | 30 | 0 | — | — | 30 |
| ER | raw-vector | 30 | 30 | 27 | 0 | 0 |
| ER | second-thought | 30 | 30 | 30 | 0 | 0 |

Chat usage was 272 live attempts, 724 replay hits, and 106,502 live tokens at an estimated USD 0.03865.

Both policies receive the same gold annotations and transcript turns. This ablation measures reasoning with supplied structure.

Second Thought Deletion is pending while the engine forget port is unavailable.

[Run artifact and usage](eval/results/meme/oracle/dev-20261206T144316Z-67f689b4.json)
<!-- MEME:END -->

The [MEME dataset](https://huggingface.co/datasets/meme-benchmark/MEME) by Jung,
Rubinstein, Uselis, Yun, and Oh is licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Cite *MEME:
Multi-entity & Evolving Memory Evaluation*, [arXiv:2605.12477](https://arxiv.org/abs/2605.12477).
The [upstream code](https://github.com/SeokwonJung-Jay/MEME-public/tree/c34f44be3a99078e9fb2afeb355abd6325083333)
is MIT-licensed. The verbatim judge templates carry the [MIT notice](eval/meme/LICENSE).
This run substitutes DeepSeek V4.1 Flash for GPT-4o through the local signed-in
Ollama daemon. Both policies use the same DeepSeek answerer and answer prompt.

Run `make fetch-bench` to fetch the pinned nofiller data and upstream judge.
The verified nofiller SHA-256 is
`6f70485c6c8368f28ce7125aa5d5adca21cc170838b66d023578f99c84cb1bce`.
The [adapter notes](eval/meme/README.md) describe the input annotations, scoring,
and replay workflow.

## What forget means here

A forget request destroys record keys and removes dependent claims, raw payloads, summaries,
decisions, and model judgments from the live session. It rebuilds search indexes, checkpoints
the WAL, and vacuums SQLite. The receipt counts matches from a raw database and WAL scan for
terms of at least six bytes. Shorter terms are checked in stored text, including decrypted
live records and search documents. The scans are smoke tests. The rebuilt indexes and destroyed
keys provide the structural checks.
A tombstone blocks re-import and re-inference. An explicit re-telling requires consent.
A restriction limits use for a purpose while leaving the evidence available for other allowed purposes.

Verify a downloaded receipt with `uv run --locked second-thought verify-receipt receipt.json`.
Compare its signer to the deployment key at `/.well-known/second-thought-signing-key` to
establish who signed it. The receipt includes the previous receipt's hash. In S5 part 1 its
leak-probe status is `not_run`.

The receipt lists copies outside this guarantee:

- Volume snapshots taken before a forget can still contain the wrapped keys. Scheduled snapshots
  are disabled in this deployment. With the server stopped, supply the existing key through
  `ST_MASTER_KEY` and the replacement through `NEW_MASTER_KEY`, then run
  `uv run --locked second-thought rotate-master-key`. Configure the server with the replacement
  and retire the old key. Production needs a KMS with key backups separate from data backups.
- Text already sent to a cloud LLM is subject to the provider's retention policy.
- External copies include chat transcripts, operator screenshots, and the isolated demo baseline.
- Process memory may temporarily retain plaintext.
- Block-level storage remnants are outside SQLite's control.
