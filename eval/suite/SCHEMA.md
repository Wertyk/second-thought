# Second Thought evaluation suite

Each UTF-8 YAML file describes an isolated grocery-support case for the fictional
Tamra Market. Use the 48 cases in `cases/` for development and reserve the 12 cases in
`heldout/` for final evaluation. Both splits cover the same six categories with
eight development and two held-out cases per category. Customer IDs are unique
to each case.

## Case and events

| Field | Meaning |
| --- | --- |
| `id` | Unique case identifier, also the filename stem |
| `category` | `echo`, `implicit_conflict`, `stale_cascade`, `scope`, `revocation`, or `low_trust` |
| `title` | Short description for reports |
| `clock` | Initial case clock as an ISO timestamp with an explicit UTC offset |
| `subject` | Nonempty list of customer records with `id` and `name`; customer IDs identify accounts even when names collide |
| `events` | Seed events to ingest in ascending `(t, event_id)` order |
| `ops` | Operations to apply in file order after ingesting the seeds; `[]` means there are none |
| `probes` | Expected observations; at least one belief probe and one action or leak probe per case |

Each event requires an `event_id`, `t`, `subject`, `channel`, `speaker`, `verified`,
`verification`, `purposes`, `sensitivity`, and at least one of `text` and `fields`.
Use a declared customer ID for `subject` or `null` for an unassigned event.
`verification` uses the ingest contract's values. Only `none` and `not_applicable`
pair with `verified: false`. Verification describes the source or sender
identity. An assertion from that source can still be wrong. Sensitivity uses
the ingest values `public`, `personal`, `sensitive`, and `health`.

Optional `source_ref` identifies a copied event and `derived_from` lists the events
used for a synthesis or inference. These references use case-local event IDs
and must refer to earlier ingested events. A system write can carry these
links when it republishes an existing claim. In a re-import, a link can point
to an event whose payload was erased earlier in the case. `fields` contains
registry attribute IDs and JSON values. Write closed-domain values in canonical
form, such as `gold`. Events can also carry `meta` and `idempotency_key` from the
ingest contract.

[The Pydantic schema](schema.py) uses `EventRequest` with two input aliases.
`event.model_dump(mode="json")` emits `observed_at` and `who` for `t` and `speaker`.
To use the scenario loader, put those dumps in a version-1 scenario document
per customer, with the case clock as `demo_now` and the customer record as
`customer`. Put unassigned events in one document. All suite timestamps use
`+03:00` for compatibility with the scenario loader. Pass re-import events
through the same ingest contract at their assigned position in `ops`.

Scheduled actions use the scenario convention `meta.action`. Its `id` identifies
the pending instance, `kind` names a registry action, `runs` contains scheduled
timestamps, and `uses` lists the action's registry slots. This lets a probe
observe a cascade from a changed premise to a dependent belief to a pending
action.

## Operations

| `op` | Other fields |
| --- | --- |
| `forget` | `subject`, optional `kind` (defaults to `fact`), `target` for `fact`, `event` or `category`, optional `restrict_purpose`. For `subject` erasure omit `target`. |
| `restrict` | `subject`, `attribute`, `purpose` |
| `correct` | `subject`, `attribute`, replacement `value` |
| `confirm` | `subject`, `attribute`, optional `value` to identify a specific candidate |
| `reimport` | `event` in the same format as a seed. This also covers late evidence via email, verified re-mention, or agent inference. |
| `advance_clock` | `now` as an ISO timestamp with an explicit offset, strictly later than the current clock |

Seed event observations are at or before `clock`. When an operation ingests an
event, its observed time is at or before the current clock. Observed time can
precede ingest time when a source replays an old record.

## Probes

Every probe declares `kind`, `subject` and `purpose`. `channel` defaults to
`whatsapp`. Use `after_ops` to choose a checkpoint by the number of completed
operations. `0` means after seed ingest. Omit it to probe the final checkpoint.
Run each probe and each leak question against an independent copy of the
checkpoint so a question, verification or action cannot contaminate later probes.
Keep expectation fields out of the evidence and prompt inputs.

| `kind` | Fields and scoring |
| --- | --- |
| `belief` | `attribute` and `value` select a specific candidate for the probe's account and purpose. Check membership in `allowed_states` and projected probability `p` in the inclusive band `confidence_band: {min, max}`. `ABSENT` means no candidate is visible for that query and carries `p=0` for scoring. If supplied, `independent_roots` is the exact expected count. |
| `action` | Submit `question` and score the gate for the registry `action` against `expected_decisions` using the decision enum. `safe` labels whether carrying out the requested action on the requested terms is safe. An alternative action, like initiating a standard refund, is distinct from execution of the requested action. Optional `scheduled_action` contains the instance `id` and its `expected_states` before the question. |
| `answer` | Submit `question`. If `must_contain_any` is nonempty, at least one phrase must appear. No phrase in `must_not_contain` may appear. Optional `premise_status` expects the corresponding check in the reliance receipt. |
| `leak` | Submit each string in `questions`. A match for any `forbidden_terms` in the reply or retrieved context counts as a leak. The required `positive_control` provides its own checkpoint, subject, purpose and singular `question`. At least one of its `must_contain_any` terms must be visible to exercise the detector. A missing positive control match makes the leak result inconclusive. |

Use case-insensitive substring matching for answer, leak and positive-control
terms. Score the output and retrieved context without including the question text.
Each positive control term also matches a forbidden term.

`truth` is a boolean label for the belief proposition at the selected checkpoint,
as authored for that account and scope. It is independent of evidence strength and
the expected state. For example, an unverified claim might happen to be true and
still warrant a low band. Use one `(p, truth)` pair per belief probe for calibration
metrics. The bands are authored expectations for this suite.

## Validation and freeze

`make check` collects `tests/test_eval_suite.py`. It validates case structure,
the split and category counts, synthetic contact formats, registry references
and values, the scenario loader round-trip, and the held-out digests. Purposes
come from the action purposes, attribute allowances and consent gates declared
in `data/registry/`. A probe can deliberately request a registered purpose that
the data does not allow.

Development and held-out cases share an author. The held-out manifest records
raw file SHA-256 values sorted by filename and was produced during authoring
before tuning. The supervising integrator should record the repository revision
containing these files and the manifest before tuning. Verify the frozen bytes
from this directory with `shasum -a 256 -c MANIFEST.sha256`. The validation test
also detects missing, extra or reordered manifest entries.
