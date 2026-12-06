PRAGMA busy_timeout = 5000;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;
PRAGMA recursive_triggers = ON;
PRAGMA temp_store = MEMORY;

BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS subject_keys (
    subject_id TEXT PRIMARY KEY NOT NULL,
    wrapped BLOB NOT NULL,
    master_version INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS deks (
    dek_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT NOT NULL REFERENCES subject_keys(subject_id) ON DELETE CASCADE,
    wrapped BLOB NOT NULL,
    kind TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS deks_subject ON deks(subject_id);

-- DEK references intentionally have no foreign key: deleting the key leaves the ledger intact.
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT,
    channel TEXT NOT NULL,
    speaker_role TEXT NOT NULL,
    speaker_ref TEXT NOT NULL,
    verification TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    recorded_at INTEGER NOT NULL,
    capture_purposes TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    payload_ct BLOB,
    payload_dek TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('pending_extraction', 'extracted', 'extraction_failed', 'shredded')),
    shredded_at INTEGER,
    shred_receipt_id TEXT,
    idempotency_key TEXT UNIQUE,
    CHECK (
        (status = 'shredded' AND payload_ct IS NULL AND shredded_at IS NOT NULL)
        OR (status <> 'shredded' AND payload_ct IS NOT NULL
            AND shredded_at IS NULL AND shred_receipt_id IS NULL)
    )
) STRICT;
CREATE INDEX IF NOT EXISTS events_subject_observed ON events(subject_id, observed_at);
CREATE INDEX IF NOT EXISTS events_subject_recorded ON events(subject_id, recorded_at);

CREATE TRIGGER IF NOT EXISTS events_keep_provenance
BEFORE UPDATE OF event_id, subject_id, channel, speaker_role, speaker_ref, verification,
    observed_at, recorded_at, capture_purposes, meta, payload_dek, idempotency_key ON events
BEGIN
    SELECT RAISE(ABORT, 'event provenance is immutable');
END;

CREATE TRIGGER IF NOT EXISTS events_keep_payload
BEFORE UPDATE OF payload_ct, status, shredded_at, shred_receipt_id ON events
WHEN OLD.status = 'shredded'
    OR (NEW.status <> 'shredded' AND (
        NEW.payload_ct IS NOT OLD.payload_ct OR OLD.status <> 'pending_extraction'
    ))
BEGIN
    SELECT RAISE(ABORT, 'invalid event update');
END;

CREATE TRIGGER IF NOT EXISTS events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events can only be shredded');
END;

-- Also protects the ledger from INSERT OR REPLACE on connections without recursive triggers.
CREATE TRIGGER IF NOT EXISTS events_no_replace
BEFORE INSERT ON events
WHEN EXISTS (
    SELECT 1 FROM events WHERE event_id = NEW.event_id OR idempotency_key = NEW.idempotency_key
)
BEGIN
    SELECT RAISE(ABORT, 'event already exists');
END;

CREATE TABLE IF NOT EXISTS event_links (
    child_event_id TEXT NOT NULL REFERENCES events(event_id),
    parent_event_id TEXT NOT NULL REFERENCES events(event_id),
    rel TEXT NOT NULL CHECK (rel IN ('summary_of', 'relays', 'writeback_of', 'reply_to', 'derived_from')),
    PRIMARY KEY (child_event_id, parent_event_id, rel),
    CHECK (child_event_id <> parent_event_id)
) STRICT;
CREATE INDEX IF NOT EXISTS event_links_parent ON event_links(parent_event_id);

CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY NOT NULL,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    subject_id TEXT NOT NULL,
    scope_kind TEXT NOT NULL,
    scope_ref TEXT,
    attribute TEXT NOT NULL,
    value_key BLOB NOT NULL,
    value_ct BLOB NOT NULL,
    quote_ct BLOB,
    dek_id TEXT NOT NULL,
    polarity INTEGER NOT NULL CHECK (polarity IN (-1, 1)),
    basis TEXT NOT NULL CHECK (basis IN
        ('stated', 'hearsay', 'restated', 'inferred', 'intent', 'system_record', 'verified', 'presupposed')),
    hedge TEXT NOT NULL,
    attributed_to TEXT,
    source_type TEXT NOT NULL,
    relay_chain TEXT NOT NULL,
    root_id TEXT NOT NULL,
    root_kind TEXT NOT NULL CHECK (root_kind IN ('self', 'op', 'sor', 'verify', 'derived')),
    parent_claim_id TEXT REFERENCES claims(claim_id) ON DELETE SET NULL,
    valid_from INTEGER,
    valid_from_hi INTEGER,
    valid_to INTEGER,
    future_dated INTEGER NOT NULL CHECK (future_dated IN (0, 1)),
    observed_at INTEGER NOT NULL,
    recorded_at INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'pending_consent')),
    extractor TEXT NOT NULL,
    judgment_hash TEXT
) STRICT;
CREATE INDEX IF NOT EXISTS claims_slot ON claims(subject_id, attribute, status);
CREATE INDEX IF NOT EXISTS claims_root ON claims(root_id);
CREATE INDEX IF NOT EXISTS claims_event ON claims(event_id);
CREATE INDEX IF NOT EXISTS claims_value ON claims(value_key);
CREATE INDEX IF NOT EXISTS claims_parent ON claims(parent_claim_id);

CREATE TABLE IF NOT EXISTS claim_premises (
    claim_id TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    premise_claim_id TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    PRIMARY KEY (claim_id, premise_claim_id)
) STRICT;
CREATE INDEX IF NOT EXISTS claim_premises_premise ON claim_premises(premise_claim_id);

CREATE TABLE IF NOT EXISTS beliefs (
    belief_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT NOT NULL,
    attribute TEXT NOT NULL,
    scope_kind TEXT NOT NULL,
    scope_ref TEXT,
    value_key BLOB,
    b REAL NOT NULL,
    d REAL NOT NULL,
    u REAL NOT NULL,
    a REAL NOT NULL,
    p REAL NOT NULL,
    ev_pos REAL NOT NULL,
    ev_neg REAL NOT NULL,
    n_mentions INTEGER NOT NULL,
    n_roots INTEGER NOT NULL,
    roots TEXT NOT NULL,
    state TEXT NOT NULL,
    reasons TEXT NOT NULL,
    valid_from INTEGER,
    valid_to INTEGER,
    announced INTEGER NOT NULL DEFAULT 0,
    computed_for INTEGER NOT NULL,
    recorded_at INTEGER NOT NULL,
    tombstone_id TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS beliefs_subject_attribute ON beliefs(subject_id, attribute);

CREATE TABLE IF NOT EXISTS baseline_facts (
    subject_id TEXT NOT NULL,
    attribute TEXT NOT NULL,
    scope_kind TEXT NOT NULL,
    scope_ref TEXT NOT NULL,
    claim_id TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    n_mentions INTEGER NOT NULL,
    PRIMARY KEY (subject_id, attribute, scope_kind, scope_ref)
) STRICT;

CREATE TABLE IF NOT EXISTS belief_events (
    belief_event_id INTEGER PRIMARY KEY,
    belief_id TEXT NOT NULL,
    from_state TEXT,
    to_state TEXT NOT NULL,
    p_before REAL,
    p_after REAL NOT NULL,
    cause_kind TEXT NOT NULL,
    cause_id TEXT NOT NULL,
    recorded_at INTEGER NOT NULL,
    sim_t INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS claim_retirements (
    claim_id TEXT PRIMARY KEY NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    valid_to INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS invalidations (
    invalidation_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT NOT NULL,
    attribute TEXT NOT NULL,
    scope_kind TEXT NOT NULL,
    scope_ref TEXT,
    value_key BLOB,
    reason TEXT NOT NULL,
    cause_claim_id TEXT REFERENCES claims(claim_id),
    cause_event_id TEXT REFERENCES events(event_id),
    cause_observed_at INTEGER NOT NULL,
    origin TEXT NOT NULL,
    judgment_hash TEXT,
    depth INTEGER NOT NULL,
    recorded_at INTEGER NOT NULL,
    cleared_at INTEGER,
    cleared_by TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS graph_edges (
    src TEXT NOT NULL,
    rel TEXT NOT NULL,
    dst TEXT NOT NULL,
    origin TEXT NOT NULL,
    judgment_hash TEXT,
    PRIMARY KEY (src, rel, dst, origin)
) STRICT;

CREATE TABLE IF NOT EXISTS actions (
    action_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT NOT NULL,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    params_ct BLOB,
    dek_id TEXT,
    scheduled_for INTEGER,
    executed_at INTEGER
) STRICT;
CREATE INDEX IF NOT EXISTS actions_writebacks ON actions(subject_id, type, status, executed_at);

CREATE TABLE IF NOT EXISTS action_uses (
    action_use_id INTEGER PRIMARY KEY,
    action_id TEXT NOT NULL REFERENCES actions(action_id) ON DELETE CASCADE,
    belief_id TEXT,
    claim_id TEXT REFERENCES claims(claim_id) ON DELETE SET NULL,
    value_key BLOB NOT NULL,
    p_at_use REAL,
    state_at_use TEXT
) STRICT;
CREATE INDEX IF NOT EXISTS action_uses_action ON action_uses(action_id);

CREATE TABLE IF NOT EXISTS decisions (
    decision_id TEXT PRIMARY KEY NOT NULL,
    turn_event_id TEXT NOT NULL REFERENCES events(event_id),
    reply_event_id TEXT REFERENCES events(event_id),
    kind TEXT NOT NULL,
    body_ct BLOB,
    dek_id TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS decision_uses (
    decision_id TEXT NOT NULL REFERENCES decisions(decision_id) ON DELETE CASCADE,
    belief_id TEXT NOT NULL,
    PRIMARY KEY (decision_id, belief_id)
) STRICT;

CREATE TABLE IF NOT EXISTS source_reliability (
    source_type TEXT NOT NULL,
    attr_class TEXT NOT NULL,
    alpha REAL NOT NULL,
    beta REAL NOT NULL,
    recorded_at INTEGER NOT NULL,
    cause TEXT NOT NULL,
    PRIMARY KEY (source_type, attr_class, recorded_at, cause)
) STRICT;

CREATE TABLE IF NOT EXISTS outcomes (
    outcome_id TEXT PRIMARY KEY NOT NULL,
    p_at_resolution REAL NOT NULL,
    attribute TEXT NOT NULL,
    source_types TEXT NOT NULL,
    outcome INTEGER NOT NULL CHECK (outcome IN (0, 1)),
    resolved_by TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS embeddings (
    item_kind TEXT NOT NULL,
    item_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL,
    PRIMARY KEY (item_kind, item_id, model_id)
) STRICT;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY NOT NULL,
    value TEXT NOT NULL
) STRICT;
INSERT INTO meta(key, value) VALUES ('schema_version', '1') ON CONFLICT(key) DO NOTHING;

-- S3 cascade, actions and system-of-record state
CREATE TABLE IF NOT EXISTS action_revisions (
    revision_id INTEGER PRIMARY KEY,
    action_id TEXT NOT NULL REFERENCES actions(action_id),
    agent TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    recorded_at INTEGER NOT NULL,
    body_ct BLOB NOT NULL,
    dek_id TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS action_revisions_subject
    ON action_revisions(subject_id, agent, recorded_at, observed_at);

CREATE TABLE IF NOT EXISTS belief_resolutions (
    claim_id TEXT PRIMARY KEY REFERENCES claims(claim_id)
) STRICT;

CREATE TABLE IF NOT EXISTS cascade_processed (
    event_id TEXT PRIMARY KEY REFERENCES events(event_id)
) STRICT;

CREATE TABLE IF NOT EXISTS sor_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    attribute TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    effective_at INTEGER NOT NULL,
    body_ct BLOB NOT NULL,
    dek_id TEXT NOT NULL
) STRICT;

-- S5 forgetting
CREATE TABLE IF NOT EXISTS tombstones (
    tombstone_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT NOT NULL,
    attribute TEXT,
    category TEXT,
    scope TEXT NOT NULL,
    slot_hmac BLOB,
    value_hmac BLOB,
    blocks TEXT NOT NULL,
    consent_required_for TEXT NOT NULL,
    receipt_id TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS leak_probe_hashes (
    receipt_id TEXT NOT NULL,
    attribute TEXT NOT NULL,
    digest BLOB NOT NULL,
    PRIMARY KEY (receipt_id, attribute, digest)
) STRICT;

CREATE TABLE IF NOT EXISTS restrictions (
    restriction_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT NOT NULL,
    category TEXT NOT NULL,
    purpose TEXT NOT NULL,
    recorded_at INTEGER NOT NULL,
    lifted_at INTEGER
) STRICT;

CREATE TABLE IF NOT EXISTS consent_requests (
    request_id TEXT PRIMARY KEY NOT NULL,
    subject_id TEXT NOT NULL,
    claim_id TEXT REFERENCES claims(claim_id) ON DELETE SET NULL,
    tombstone_id TEXT REFERENCES tombstones(tombstone_id),
    status TEXT NOT NULL,
    recorded_at INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS blocked_writes (
    blocked_write_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    subject_id TEXT NOT NULL,
    attribute TEXT NOT NULL,
    basis TEXT NOT NULL,
    tombstone_id TEXT REFERENCES tombstones(tombstone_id),
    recorded_at INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS receipts (
    receipt_id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL,
    body_json TEXT NOT NULL,
    signature TEXT NOT NULL,
    key_id TEXT NOT NULL,
    prev_hash TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS redacted_evidence (
    claim_id TEXT PRIMARY KEY REFERENCES claims(claim_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE IF NOT EXISTS tombstone_exceptions (
    tombstone_id TEXT NOT NULL REFERENCES tombstones(tombstone_id),
    attribute TEXT NOT NULL,
    value_key BLOB NOT NULL,
    PRIMARY KEY (tombstone_id, attribute, value_key)
) STRICT;

CREATE TABLE IF NOT EXISTS baseline_documents (
    document_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    attribute TEXT,
    value_key BLOB,
    recorded_at INTEGER NOT NULL,
    body_ct BLOB NOT NULL,
    dek_id TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS baseline_document_slot
    ON baseline_documents(subject_id, attribute, recorded_at);

-- A shredded event keeps its ledger identity, but no key reference.
DROP TRIGGER IF EXISTS events_keep_provenance;
CREATE TRIGGER events_keep_provenance
BEFORE UPDATE OF event_id, subject_id, channel, speaker_role, speaker_ref, verification,
    observed_at, recorded_at, capture_purposes, meta, idempotency_key ON events
BEGIN
    SELECT RAISE(ABORT, 'event provenance is immutable');
END;
CREATE TRIGGER IF NOT EXISTS events_keep_payload_key
BEFORE UPDATE OF payload_dek ON events
WHEN NOT (NEW.status = 'shredded' AND OLD.status <> 'shredded' AND NEW.payload_dek = '')
BEGIN
    SELECT RAISE(ABORT, 'event key can only be cleared by shredding');
END;
-- End S5 forgetting

-- S4 model boundary
CREATE TABLE IF NOT EXISTS llm_judgments (
    judgment_id TEXT PRIMARY KEY NOT NULL,
    input_hash TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_id TEXT NOT NULL,
    output_ct BLOB,
    dek_id TEXT,
    valid INTEGER NOT NULL,
    repaired INTEGER NOT NULL,
    fallback INTEGER NOT NULL,
    mode TEXT NOT NULL,
    latency INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost REAL NOT NULL,
    recorded_at INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS judgments_hash ON llm_judgments(input_hash);
CREATE INDEX IF NOT EXISTS judgments_subject ON llm_judgments(subject_id, recorded_at);

CREATE TABLE IF NOT EXISTS judgment_inputs (
    judgment_id TEXT NOT NULL REFERENCES llm_judgments(judgment_id) ON DELETE CASCADE,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    PRIMARY KEY (judgment_id, event_id)
) STRICT;
CREATE INDEX IF NOT EXISTS judgment_inputs_event ON judgment_inputs(event_id);

CREATE TABLE IF NOT EXISTS budget_ledger (
    reservation_id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL,
    utc_day TEXT NOT NULL,
    reserved_usd TEXT NOT NULL,
    actual_usd TEXT
) STRICT;
CREATE INDEX IF NOT EXISTS budget_day ON budget_ledger(utc_day);
CREATE INDEX IF NOT EXISTS budget_session ON budget_ledger(session_id);

CREATE TABLE IF NOT EXISTS search_claims (
    search_id INTEGER PRIMARY KEY,
    claim_id TEXT NOT NULL UNIQUE REFERENCES claims(claim_id),
    model_id TEXT NOT NULL
) STRICT;
CREATE VIRTUAL TABLE IF NOT EXISTS fts_claims USING fts5(
    body, content='', contentless_delete=1
);
INSERT INTO fts_claims(fts_claims, rank) VALUES ('secure-delete', 1);
-- vec_claims is a disposable vec0 index built at the active model's dimension.
-- End S4 model boundary

COMMIT;
