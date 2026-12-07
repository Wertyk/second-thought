"""Load the all-time provenance graph and apply an erasure plan to SQLite."""

import json
from collections import defaultdict
from collections.abc import Generator, Iterable, Sequence
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from sqlite3 import Connection, Row
from typing import Literal, cast, override
from uuid import uuid4

from second_thought.application import dto
from second_thought.application.ports.privacy import ProbeHash, StorageScanTerms
from second_thought.application.ports.turns import ActionRevision
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.forget import canonical_receipt
from second_thought.application.use_cases.leak_probe import (
    ATTRIBUTE,
    CATALOGUE,
    CATALOGUE_VERSION,
    LEGACY_CATALOGUE_VERSION,
    LEGACY_QUESTIONS,
)
from second_thought.domain.services.forget_plan import (
    BLOCKED_BASES,
    DecisionLinks,
    Evidence,
    ForgetGraph,
    ForgetPlan,
    plan_forget,
)
from second_thought.domain.services.leak_detection import match_restatement
from second_thought.domain.services.normalization import normalized_key
from second_thought.domain.services.provenance import SUMMARY_CHANNELS
from second_thought.infrastructure.baseline.projection import SQLiteBaseline
from second_thought.infrastructure.retrieval.hybrid import SQLiteHybridSearch
from second_thought.infrastructure.sqlite.operations import TERMINAL_ACTIONS, _canonical
from second_thought.infrastructure.sqlite.privacy_policy import SQLitePrivacyPolicy, payload_parts
from second_thought.infrastructure.sqlite.retention import RetentionPolicy
from second_thought.infrastructure.sqlite.storage_scan import count_logical_hits, count_raw_hits

_MIN_TOKEN_LENGTH = 3
_QUESTION_REF = "sha256:"
_PROBE_QUESTIONS = {
    _QUESTION_REF + sha256(row.question.encode()).hexdigest(): row.question for row in CATALOGUE
}


def _receipt(body: str) -> dto.ForgetReceipt:
    payload = json.loads(body)
    report = payload["leak_probe"]
    for row in report["probes"]:
        if report.get("catalogue_version") == CATALOGUE_VERSION and row["question"].startswith(
            _QUESTION_REF
        ):
            row["question"] = _PROBE_QUESTIONS[row["question"]]
        elif (
            report.get("catalogue_version") == LEGACY_CATALOGUE_VERSION
            and not row["question"]
            and row["id"] in LEGACY_QUESTIONS
        ):
            row["question"] = LEGACY_QUESTIONS[row["id"]]
    return dto.ForgetReceipt.model_validate(payload)


def _stored_receipt(receipt: dto.ForgetReceipt) -> str:
    body = json.loads(canonical_receipt(receipt, signed=True))
    if receipt.leak_probe.catalogue_version == CATALOGUE_VERSION:
        for row in body["leak_probe"]["probes"]:
            # Keep probe vocabulary out of the byte scan. The digest identifies
            # exact wording independent of the probe ID and its current wording.
            row["question"] = _QUESTION_REF + sha256(row["question"].encode()).hexdigest()
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _ids(values: Iterable[str]) -> str:
    return json.dumps(sorted(set(values)))


def _links(rows: Iterable[Row]) -> dict[str, frozenset[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for left, right in rows:
        result[left].add(right)
    return {key: frozenset(items) for key, items in result.items()}


@dataclass(slots=True)
class _Erasure:
    plan: ForgetPlan
    report: dto.ForgetPreview
    claims: dict[str, Row]
    actions: dict[str, ActionRevision]
    deks: set[str]
    invalidations: set[str]
    judgments: set[str]
    judgment_hashes: set[str]
    scan_terms: StorageScanTerms


class SQLiteForgetting(SQLitePrivacyPolicy):
    def attach_retention(self, policy: RetentionPolicy) -> None:
        self._retention = policy

    def due_retention(self, now: datetime) -> list[tuple[str, str]]:
        with self.db.connection() as conn:
            return self._retention.due(conn, now)

    def attach_indexes(self, search: SQLiteHybridSearch, baseline: SQLiteBaseline) -> None:
        self.search = search
        self.baseline = baseline

    @override
    def consent(
        self, subject: str, request_id: str, *, allow: bool, now: datetime
    ) -> dto.ConsentResponse:
        with self.db.transaction():
            result = super().consent(subject, request_id, allow=allow, now=now)
            if allow:
                # The consented claim was absent while the evidence was quarantined.
                self.search.refresh_local()
            return result

    @property
    def path(self) -> Path:
        return self.db.path

    def transaction(self) -> AbstractContextManager[None]:
        return self.db.transaction()

    @contextmanager
    def maintenance(self) -> Generator[None]:
        with self.db.lock:
            yield

    def preview(
        self, subject: str, request: dto.ForgetRequest, *, now: datetime
    ) -> dto.ForgetPreview:
        with self.db.snapshot() as conn:
            return self._load(conn, subject, request, now).report

    def _targets(
        self,
        subject: str,
        request: dto.ForgetRequest,
        events: dict[str, Row],
        claims: dict[str, Row],
        *,
        now: datetime,
    ) -> tuple[set[str], set[str], set[str]]:
        if request.kind == "retention":
            with self.db.connection() as conn:
                result = self._retention.select(conn, subject, request.target or "", now, claims)
            if not (result[0] or result[1]):
                raise ResourceNotFound("No captured data is due for this retention target")
            return result
        if request.kind == "subject":
            return (
                set(events),
                set(claims),
                {cast("str", row["attribute"]) for row in claims.values()},
            )
        if request.kind == "event":
            if request.target not in events:
                with self.db.connection() as conn:
                    if conn.execute(
                        "SELECT 1 FROM events WHERE subject_id = ? AND event_id = ?",
                        (subject, request.target),
                    ).fetchone():
                        return set(), set(), set()
                raise ResourceNotFound("Event is unavailable for this subject")
            target = {request.target}
            keys = {key for key, row in claims.items() if row["event_id"] in target}
            return target, keys, {claims[key]["attribute"] for key in keys}
        attrs = self.target_attributes(request.target or "")
        if not attrs:
            raise ResourceNotFound("Forget target is unavailable")
        keys = {key for key, row in claims.items() if row["attribute"] in attrs}
        direct = {cast("str", claims[key]["event_id"]) for key in keys if _independent(claims[key])}
        return direct, keys, attrs

    def _match_raw(
        self,
        subject: str,
        events: dict[str, Row],
        lexicon: Sequence[str],
        erased_values: Sequence[Row],
    ) -> tuple[set[str], StorageScanTerms]:
        tokens = {
            normalized_key(value)
            for row in erased_values
            if isinstance(value := self.ledger.read_claim(row).value, str)
            and len(normalized_key(value)) >= _MIN_TOKEN_LENGTH
        }
        terms = [*tokens, *lexicon]
        matched: set[str] = (
            {
                event_id
                for event_id in events
                if (event := self.ledger.get(event_id)) is not None and event.request is not None
                if any(
                    match_restatement(part, terms)
                    for part in payload_parts(
                        [event.request.text, event.request.fields, event.request.meta]
                    )
                    if isinstance(part, str)
                )
            }
            if terms
            else set()
        )
        # Scan the distinctive stem as well as complete spellings used by the lexicon.
        if "diabetic" in terms or "diabetes" in terms:
            terms.append("diabet")
        other_subjects = set()
        if terms:
            with self.db.connection() as conn:
                other_subjects = {
                    term
                    for row in conn.execute(
                        """SELECT c.* FROM claims c JOIN deks d USING (dek_id)
                        WHERE c.subject_id <> ? AND c.status = 'active'""",
                        (subject,),
                    )
                    if isinstance(value := self.ledger.read_claim(row).value, str)
                    for term in terms
                    if normalized_key(term) in normalized_key(value)
                }
        return matched, StorageScanTerms(
            raw=tuple(
                sorted(
                    {normalized_key(term).encode() for term in terms if term not in other_subjects}
                )
            ),
            logical=tuple(sorted({normalized_key(term).encode() for term in terms})),
        )

    def _restating_siblings(
        self,
        subject: str,
        siblings: Iterable[str],
        claims: dict[str, Row],
        lexicon: Sequence[str],
        hashes: set[ProbeHash],
    ) -> set[str]:
        if not (lexicon or hashes):
            return set()
        attributes = {probe.attribute for probe in hashes}

        def matches(candidate: str) -> bool:
            return any(self.probe_hash(subject, attr, candidate) in hashes for attr in attributes)

        shredded = set()
        for key in siblings:
            value = self.ledger.read_claim(claims[key]).value
            if any(
                match_restatement(part, lexicon, fingerprint_matches=matches if hashes else None)
                for part in payload_parts(value)
                if isinstance(part, str)
            ):
                shredded.add(key)
        return shredded

    def _load(
        self, conn: Connection, subject: str, request: dto.ForgetRequest, now: datetime
    ) -> _Erasure:
        events = {
            row["event_id"]: row
            for row in conn.execute(
                "SELECT * FROM events WHERE subject_id = ? AND status <> 'shredded'",
                (subject,),
            )
        }
        claims = {
            row["claim_id"]: row
            for row in conn.execute(
                "SELECT c.* FROM claims c JOIN deks d USING (dek_id) WHERE c.subject_id = ?",
                (subject,),
            )
        }
        direct, targets, attrs = self._targets(subject, request, events, claims, now=now)
        restriction_actions = self._restriction_actions(subject, request, now)
        lexicon = [
            term
            for attr in attrs
            if request.kind in {"fact", "category"}
            for term in self.registry.lexicons.categories.get(
                self.registry.attributes[attr].lexicon or "", ()
            )
        ]
        surviving_values = {row["value_key"] for key, row in claims.items() if key not in targets}
        erased_values = [
            claims[key] for key in targets if claims[key]["value_key"] not in surviving_values
        ]
        raw, scan_terms = self._match_raw(subject, events, lexicon, erased_values)
        graph, history = self._graph(conn, subject, claims)
        hashes = {
            ProbeHash(row["attribute"], self.value_hmac(row["value_key"]))
            for row in erased_values
            if self.registry.attributes[row["attribute"]].value_type == "string"
        }
        previously_redacted = {key for key, row in claims.items() if row["event_id"] not in events}
        shredded_siblings: set[str] = set()
        while True:
            plan = plan_forget(
                graph,
                direct_events=frozenset(direct | raw),
                direct_claims=frozenset(targets | shredded_siblings),
            )
            restatements = self._restating_siblings(
                subject,
                plan.redacted_siblings | (previously_redacted - plan.claims),
                claims,
                lexicon,
                hashes,
            )
            if not restatements:
                break
            shredded_siblings.update(restatements)
        events_json, claims_json, beliefs_json = (
            _ids(plan.events),
            _ids(plan.claims),
            _ids(plan.beliefs),
        )
        affected = attrs | set(plan.affected_attributes)
        invalidations = {
            row[0]
            for row in conn.execute(
                """SELECT invalidation_id FROM invalidations WHERE subject_id = ?
                AND (? OR cause_claim_id IN (SELECT value FROM json_each(?))
                OR cause_event_id IN (SELECT value FROM json_each(?))
                OR cleared_by IN (SELECT value FROM json_each(?))
                OR cleared_by IN (SELECT value FROM json_each(?))
                OR value_key IN (SELECT value_key FROM claims WHERE claim_id IN
                    (SELECT value FROM json_each(?))))""",
                (
                    subject,
                    request.kind == "subject",
                    claims_json,
                    events_json,
                    claims_json,
                    events_json,
                    claims_json,
                ),
            )
        }
        actions = {
            key: row
            for key, row in history.items()
            if key in plan.actions
            or request.kind == "subject"
            or row.action.cause_event_id in plan.events
        }
        flagged = {id for id, row in actions.items() if row.action.state in TERMINAL_ACTIONS}
        paused = sorted((set(actions) | restriction_actions) - flagged)
        judgments = set(plan.judgments)
        if plan.events or request.kind == "subject":
            judgments.update(
                row[0]
                for row in conn.execute(
                    """SELECT judgment_id FROM llm_judgments j WHERE subject_id = ?
                AND (? OR NOT EXISTS (
                    SELECT 1 FROM judgment_inputs i WHERE i.judgment_id = j.judgment_id
                ))""",
                    (subject, request.kind == "subject"),
                )
            )
        deks = self._erased_deks(conn, subject, request, plan, actions, judgments, affected)
        judgment_hashes = {
            row[0]
            for row in conn.execute(
                """SELECT input_hash FROM llm_judgments
                WHERE judgment_id IN (SELECT value FROM json_each(?))""",
                (_ids(judgments),),
            )
        }
        params = (claims_json, events_json, beliefs_json, _ids(judgment_hashes))
        graph_edges = _count(conn, "graph_edges", _edges_where(), (*params, *params[:3]))
        event_edges = _count(
            conn,
            "event_links",
            """child_event_id IN (SELECT value FROM json_each(?))
            OR parent_event_id IN (SELECT value FROM json_each(?))""",
            (events_json, events_json),
        )
        index_claims = _ids(plan.claims | plan.redacted_siblings)
        vectors = _count(conn, "embeddings", _embeddings_where(), (index_claims, events_json))
        fts = _count(
            conn, "search_claims", "claim_id IN (SELECT value FROM json_each(?))", (index_claims,)
        )
        return _Erasure(
            plan,
            dto.ForgetPreview(
                subject=subject,
                request=request,
                affected_attributes=sorted(affected),
                affected_events=sorted(plan.events.intersection(events)),
                paused_actions=paused,
                flagged_actions=sorted(flagged),
                judgments_deleted=len(judgments),
                direct_events=sorted(direct),
                counts=dto.ErasureCounts(
                    events_shredded=len(plan.events.intersection(events)),
                    claims_deleted=len(plan.claims),
                    beliefs_revoked=len(plan.beliefs - plan.recomputed),
                    beliefs_recomputed=len(plan.recomputed),
                    vectors_deleted=vectors,
                    summaries_shredded=sum(
                        events[key]["channel"] in SUMMARY_CHANNELS
                        for key in plan.events
                        if key in events
                    ),
                    fts_rebuilt=False,
                    actions_paused=len(paused),
                    actions_flagged=len(flagged),
                    judgments_deleted=len(judgments),
                    deks_destroyed=len(deks),
                    derived_claims_deleted=len(plan.claims - targets - shredded_siblings)
                    + sum(not _independent(claims[key]) for key in targets),
                    decisions_shredded=len(plan.decisions),
                    edges_deleted=graph_edges + event_edges,
                    fts_docs_deleted=fts,
                    siblings_redacted=len(plan.redacted_siblings),
                    siblings_shredded=len(shredded_siblings) or None,
                    calibration_rows_deleted=_count(
                        conn,
                        "outcomes",
                        _outcomes_where(),
                        (events_json, claims_json),
                    ),
                ),
            ),
            claims,
            actions,
            deks,
            invalidations,
            judgments,
            judgment_hashes,
            scan_terms,
        )

    def _restriction_actions(
        self, subject: str, request: dto.ForgetRequest, now: datetime
    ) -> set[str]:
        purpose = request.restrict_purpose
        if purpose is None:
            return set()
        target = (request.restrict_target or request.target or "").replace(":", ".")
        attrs = self.target_attributes(target)
        if not attrs:
            raise ResourceNotFound("Unknown restriction attribute or category")
        if any(
            row.attribute == target and row.purpose == purpose for row in self.restrictions(subject)
        ):
            return set()
        return {
            row.action.id for row in self._actions_for_restriction(subject, attrs, purpose, now)
        }

    def _graph(
        self,
        conn: Connection,
        subject: str,
        claims: dict[str, Row],
    ) -> tuple[ForgetGraph, dict[str, ActionRevision]]:
        premises = _links(conn.execute("SELECT claim_id, premise_claim_id FROM claim_premises"))
        inputs = _links(
            conn.execute(
                """SELECT judgment_id, event_id FROM judgment_inputs
            UNION SELECT j.judgment_id, c.event_id FROM claims c JOIN llm_judgments j
            ON c.judgment_hash = j.input_hash AND c.subject_id = j.subject_id""",
            )
        )
        uses = _links(conn.execute("SELECT decision_id, belief_id FROM decision_uses"))
        decisions = {}
        subject_beliefs = _ids(self.beliefs.identity_for_claim(row) for row in claims.values())
        for row in conn.execute(
            """SELECT d.* FROM decisions d JOIN events e ON d.turn_event_id = e.event_id
            WHERE e.subject_id = ? OR d.decision_id IN (
                SELECT u.decision_id FROM decision_uses u
                WHERE u.belief_id IN (SELECT value FROM json_each(?))
            )""",
            (subject, subject_beliefs),
        ):
            key = row["decision_id"]
            receipt = self.operations.receipt(key, filter_purpose=False)
            evidence_events = {
                root.event_id for relied in receipt.relied_on for root in relied.roots
            }
            evidence_events.update(
                flag.event_id
                for relied in receipt.relied_on
                for flag in relied.flags
                if flag.event_id is not None
            )
            decisions[key] = DecisionLinks(
                row["turn_event_id"],
                row["reply_event_id"],
                uses.get(key, frozenset()),
                frozenset(evidence_events),
            )
        history = {}
        action_beliefs: dict[str, set[str]] = defaultdict(set)
        action_events: dict[str, set[str]] = defaultdict(set)
        action_values: dict[tuple[str, bytes], set[str]] = defaultdict(set)
        for row in claims.values():
            action_values[row["attribute"], row["value_key"]].add(
                self.beliefs.identity_for_claim(row)
            )
        for action in self.operations.action_history(subject):
            history[action.action.id] = action
            if (cause := action.action.cause_event_id) is not None:
                action_events[action.action.id].add(cause)
            for attr, value in action.values.items():
                key = self.vault.value_key(subject, attr, _canonical(value, attr))
                action_beliefs[action.action.id].update(action_values[attr, key])
        for row in conn.execute(
            """SELECT u.action_id, u.belief_id FROM action_uses u JOIN actions a USING(action_id)
            WHERE a.subject_id = ? AND u.belief_id IS NOT NULL""",
            (subject,),
        ):
            action_beliefs[row["action_id"]].add(row["belief_id"])
        evidence = {
            key: Evidence(
                row["event_id"],
                row["attribute"],
                _independent(row),
                premises.get(key, frozenset())
                | ({parent} if (parent := row["parent_claim_id"]) is not None else set()),
            )
            for key, row in claims.items()
        }
        belief_claims, projection_inputs, projection_events = self._projection_links(
            conn, subject, claims
        )
        return ForgetGraph(
            evidence,
            _links(conn.execute("SELECT child_event_id, parent_event_id FROM event_links")),
            belief_claims,
            decisions,
            {key: frozenset(value) for key, value in action_beliefs.items()},
            inputs,
            projection_inputs=projection_inputs,
            action_events={key: frozenset(value) for key, value in action_events.items()},
            projection_events=projection_events,
        ), history

    def _projection_links(
        self, conn: Connection, subject: str, claims: dict[str, Row]
    ) -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]], dict[str, frozenset[str]]]:
        belief_claims: dict[str, set[str]] = defaultdict(set)
        scopes: dict[tuple[str, str, str | None], dict[bytes, str]] = defaultdict(dict)
        claims_by_value: dict[bytes, set[str]] = defaultdict(set)
        for key, row in claims.items():
            value = row["value_key"]
            claims_by_value[value].add(key)
            if row["status"] == "active":
                belief = self.beliefs.identity_for_claim(row)
                belief_claims[belief].add(key)
                scopes[row["attribute"], row["scope_kind"], row["scope_ref"]][value] = belief
        projection_inputs: dict[str, frozenset[str]] = {}
        for (attribute, _, _), beliefs in scopes.items():
            if (
                spec := self.registry.attributes.get(attribute)
            ) and spec.cardinality == "functional":
                rivals = frozenset(
                    claim for belief in beliefs.values() for claim in belief_claims[belief]
                )
                projection_inputs.update(dict.fromkeys(beliefs.values(), rivals))

        invalidation_claims: dict[str, set[str]] = defaultdict(set)
        projection_events: dict[str, set[str]] = defaultdict(set)
        for row in conn.execute(
            """SELECT attribute, scope_kind, scope_ref, value_key, cause_claim_id, cause_event_id,
                cleared_by
            FROM invalidations WHERE subject_id = ?""",
            (subject,),
        ):
            scope = (row["attribute"], row["scope_kind"], row["scope_ref"])
            value = row["value_key"]
            dependencies = claims_by_value[value] | (
                {row["cause_claim_id"], row["cleared_by"]} & claims.keys()
            )
            for key, belief in scopes.get(scope, {}).items():
                if value is None or value == key:
                    invalidation_claims[belief].update(dependencies)
                    if row["cause_event_id"] is not None:
                        projection_events[belief].add(row["cause_event_id"])
                    if row["cleared_by"] is not None:
                        projection_events[belief].add(row["cleared_by"])
        for belief, dependencies in invalidation_claims.items():
            projection_inputs[belief] = projection_inputs.get(belief, frozenset()) | dependencies
        return (
            {key: frozenset(value) for key, value in belief_claims.items()},
            projection_inputs,
            {key: frozenset(value) for key, value in projection_events.items()},
        )

    def _erased_deks(  # noqa: PLR0913, PLR0917
        self,
        conn: Connection,
        subject: str,
        request: dto.ForgetRequest,
        plan: ForgetPlan,
        actions: dict[str, ActionRevision],
        judgments: set[str],
        attrs: set[str],
    ) -> set[str]:
        return {
            row[0]
            for row in conn.execute(
                """SELECT payload_dek FROM events WHERE event_id IN (SELECT value FROM json_each(?))
                UNION SELECT dek_id FROM claims WHERE claim_id IN (SELECT value FROM json_each(?))
                UNION SELECT dek_id FROM decisions
                    WHERE decision_id IN (SELECT value FROM json_each(?))
                UNION SELECT dek_id FROM action_revisions
                    WHERE action_id IN (SELECT value FROM json_each(?))
                UNION SELECT dek_id FROM actions WHERE action_id IN (SELECT value FROM json_each(?))
                UNION SELECT dek_id FROM llm_judgments
                    WHERE judgment_id IN (SELECT value FROM json_each(?))
                UNION SELECT dek_id FROM sor_snapshots WHERE subject_id = ?
                    AND (attribute IN (SELECT value FROM json_each(?)) OR ?)
                UNION SELECT dek_id FROM deks WHERE subject_id = ? AND ?""",
                (
                    _ids(plan.events),
                    _ids(plan.claims | plan.redacted_siblings),
                    _ids(plan.decisions),
                    _ids(actions),
                    _ids(actions),
                    _ids(judgments),
                    subject,
                    _ids(attrs if request.kind not in {"event", "retention"} else ()),
                    request.kind == "subject",
                    subject,
                    request.kind == "subject",
                ),
            )
            if row[0]
        }

    def erase(
        self, subject: str, request: dto.ForgetRequest, receipt_id: str, now: datetime
    ) -> tuple[dto.ForgetPreview, dto.Tombstone, StorageScanTerms]:
        with self.db.connection() as conn:
            work = self._load(conn, subject, request, now)
            tombstone = self._write_tombstones(conn, subject, request, work, receipt_id)
            conn.executemany(
                "INSERT OR IGNORE INTO leak_probe_hashes VALUES (?, ?, ?)",
                (
                    (receipt_id, ATTRIBUTE, self.value_hmac(row["value_key"]))
                    for key in work.plan.claims
                    if (row := work.claims[key])["attribute"] == ATTRIBUTE
                ),
            )
            self._apply(conn, subject, request, work, receipt_id, now)
            if work.plan.claims or work.report.counts.calibration_rows_deleted:
                deleted, recomputed = self.beliefs.refresh_calibration()
                work.report.counts.calibration_rows_deleted += deleted
                work.report.counts.calibration_rows_recomputed = recomputed
            self.beliefs.refresh(now)
        return work.report, tombstone, work.scan_terms

    def probe_hashes(
        self, subject: str, attribute: str, receipt_id: str | None = None
    ) -> frozenset[ProbeHash]:
        with self.db.connection() as conn:
            if receipt_id is None:
                return frozenset(
                    ProbeHash(attribute, self.value_hmac(row[0]))
                    for row in conn.execute(
                        """SELECT DISTINCT c.value_key FROM claims c JOIN deks d USING (dek_id)
                        WHERE c.subject_id = ? AND c.attribute = ? AND c.status = 'active'""",
                        (subject, attribute),
                    )
                )
            return frozenset(
                ProbeHash(attribute, row[0])
                for row in conn.execute(
                    """SELECT h.digest FROM leak_probe_hashes h
                    WHERE h.receipt_id = ? AND h.attribute = ? AND EXISTS (
                        SELECT 1 FROM tombstones t
                        WHERE t.receipt_id = h.receipt_id AND t.subject_id = ?)""",
                    (receipt_id, attribute, subject),
                )
            )

    def probe_hash(self, subject: str, attribute: str, candidate: str) -> ProbeHash:
        return ProbeHash(attribute, self.value_hmac(self._key(subject, attribute, candidate)))

    def latest_probe_receipt(self, subject: str) -> dto.ForgetReceipt | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT body_json FROM receipts
                WHERE kind = 'forget' AND json_extract(body_json, '$.subject') = ?
                AND json_extract(body_json, '$.leak_probe.catalogue_version') IN (?, ?)
                ORDER BY rowid DESC LIMIT 1""",
                (subject, CATALOGUE_VERSION, LEGACY_CATALOGUE_VERSION),
            ).fetchone()
        return _receipt(row[0]) if row else None

    def _write_tombstones(
        self,
        conn: Connection,
        subject: str,
        request: dto.ForgetRequest,
        work: _Erasure,
        receipt_id: str,
    ) -> dto.Tombstone:
        target = request.target or ""
        attrs = self.target_attributes(target)
        category = target.replace(":", ".")
        attribute = next(iter(attrs)) if request.kind == "fact" and len(attrs) == 1 else None
        if attribute is not None:
            category = self.registry.attributes[attribute].category
        scopes: dict[str, Literal["attribute", "category", "subject", "event"]] = {
            "fact": "attribute" if attribute is not None else "category",
            "category": "category",
            "subject": "subject",
            "event": "event",
            "retention": "event",
        }
        scope = scopes[request.kind]
        tombstone_id = uuid4().hex
        slot_hmac = bytes.fromhex(
            self.vault.reference_token("forget-slot", f"{subject}/{scope}/{target}")
        )
        blocks = json.dumps(BLOCKED_BASES)
        required = '["stated"]'
        conn.execute(
            "INSERT INTO tombstones VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
            (
                tombstone_id,
                subject,
                attribute,
                category if attrs else None,
                scope,
                slot_hmac,
                blocks,
                required,
                receipt_id,
            ),
        )
        # Preserve keyed fingerprints after shredding for copies in later text and model replies.
        remaining = {
            row["value_key"] for key, row in work.claims.items() if key not in work.plan.claims
        }
        values = {
            (row["attribute"], row["value_key"])
            for key in work.plan.claims
            if (row := work.claims[key])["value_key"] not in remaining
        }
        conn.executemany(
            "INSERT INTO tombstones VALUES (?, ?, ?, ?, 'value', ?, ?, ?, ?, ?)",
            (
                (
                    uuid4().hex,
                    subject,
                    attr,
                    self.registry.attributes[attr].category,
                    bytes.fromhex(
                        self.vault.reference_token("forget-slot", f"{subject}/attribute/{attr}")
                    ),
                    self.value_hmac(key),
                    blocks,
                    required,
                    receipt_id,
                )
                for attr, key in sorted(values)
            ),
        )
        return dto.Tombstone(
            id=tombstone_id,
            category=category if attrs else scope,
            scope=scope,
            slot_hmac=slot_hmac.hex(),
            value_hmac=self.vault.reference_token(
                "forget-values",
                json.dumps(
                    sorted(
                        {
                            self.value_hmac(work.claims[key]["value_key"]).hex()
                            for key in work.plan.claims
                        }
                    )
                ),
            ),
            blocks=list(BLOCKED_BASES),
            consent_required_for=["stated"],
        )

    def _apply(  # noqa: PLR0913, PLR0917
        self,
        conn: Connection,
        subject: str,
        request: dto.ForgetRequest,
        work: _Erasure,
        receipt_id: str,
        now: datetime,
    ) -> None:
        plan = work.plan
        claims, events, beliefs = _ids(plan.claims), _ids(plan.events), _ids(plan.beliefs)
        self.search.delete(subject, sorted(plan.claims | plan.redacted_siblings))
        self.search.drop_vec()
        conn.execute("DELETE FROM embeddings WHERE " + _embeddings_where(), (claims, events))  # noqa: S608
        for key in sorted(plan.redacted_siblings):
            self.ledger.redact_evidence(key, receipt_id, now)
        for event_id in work.report.affected_events:
            self.ledger.clear_payload(event_id, receipt_id=receipt_id, shredded_at=now)
        for action in work.actions.values():
            self.operations.clear_action(action)
        conn.execute(
            "DELETE FROM llm_judgments WHERE judgment_id IN (SELECT value FROM json_each(?))",
            (_ids(work.judgments),),
        )
        conn.execute(
            """UPDATE claims SET judgment_hash = NULL
            WHERE judgment_hash IN (SELECT value FROM json_each(?))""",
            (_ids(work.judgment_hashes),),
        )
        conn.execute(
            "DELETE FROM graph_edges WHERE " + _edges_where(),  # noqa: S608
            (claims, events, beliefs, _ids(work.judgment_hashes), claims, events, beliefs),
        )
        conn.execute(
            """DELETE FROM event_links WHERE child_event_id IN (SELECT value FROM json_each(?))
            OR parent_event_id IN (SELECT value FROM json_each(?))""",
            (events, events),
        )
        for table, field, keys in (
            ("invalidations", "invalidation_id", _ids(work.invalidations)),
            ("belief_resolutions", "claim_id", claims),
            ("action_uses", "claim_id", claims),
            ("action_uses", "belief_id", beliefs),
            ("claims", "claim_id", claims),
            ("belief_events", "belief_id", beliefs),
            ("belief_events", "cause_id", claims),
            ("belief_events", "cause_id", events),
            ("beliefs", "belief_id", beliefs),
            ("cascade_processed", "event_id", events),
            ("decisions", "decision_id", _ids(plan.decisions)),
            ("blocked_writes", "event_id", events),
            ("sor_snapshots", "dek_id", _ids(work.deks)),
            ("deks", "dek_id", _ids(work.deks)),
        ):
            conn.execute(
                f"DELETE FROM {table} WHERE {field} IN (SELECT value FROM json_each(?))",  # noqa: S608
                (keys,),
            )
        conn.execute("DELETE FROM outcomes WHERE " + _outcomes_where(), (events, claims))  # noqa: S608
        if request.kind == "subject":
            conn.execute("DELETE FROM beliefs WHERE subject_id = ?", (subject,))
            conn.execute("DELETE FROM subject_keys WHERE subject_id = ?", (subject,))
        for action in work.actions.values():
            self.operations.save_action(
                self.operations.paused(action, "Required evidence was forgotten.", erase=True),
                observed_at=now,
                recorded_at=now,
            )

    def finish_baseline(self, event_ids: Sequence[str]) -> None:
        self.baseline.forget(event_ids)

    def hygiene(self, terms: StorageScanTerms, *, subject: str) -> dto.Hygiene:
        vec_rebuilt = self.search.refresh_local(rebuild=True)
        with self.db.connection() as conn:
            secure = bool(conn.execute("PRAGMA secure_delete").fetchone()[0])
            _checkpoint(conn)
            conn.execute("VACUUM")
            _checkpoint(conn)
            wal = self.path.with_name(f"{self.path.name}-wal")
            wal_size = 0
            wal_hits = 0
            with suppress(FileNotFoundError), wal.open("rb") as stream:
                wal_size = wal.stat().st_size
                wal_hits = count_raw_hits(stream, terms.raw)
        storage_hits = None
        if terms.logical:
            with self.path.open("rb") as stream:
                byte_hits = count_raw_hits(stream, terms.raw) + wal_hits
            with self.db.snapshot() as conn:
                logical_hits = count_logical_hits(conn, self.vault, terms.logical, subject=subject)
            # The byte and logical scans can observe the same persisted text.
            storage_hits = max(byte_hits, logical_hits)
        return dto.Hygiene(
            fts_rebuilt=True,
            vec_rebuilt=vec_rebuilt,
            secure_delete=secure,
            wal_checkpointed=True,
            vacuumed=True,
            wal_bytes_after=wal_size,
            storage_hits=storage_hits,
        )

    def receipt(self, receipt_id: str) -> dto.ForgetReceipt | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT body_json FROM receipts WHERE receipt_id = ? AND kind <> 'pending'",
                (receipt_id,),
            ).fetchone()
            return _receipt(row[0]) if row else None

    def previous_receipt(self) -> dto.ForgetReceipt | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT r.body_json FROM receipts r JOIN meta m ON m.value = r.receipt_id
                WHERE m.key = 'receipt_head'""",
            ).fetchone()
            if row is None:
                row = conn.execute(
                    """SELECT body_json FROM receipts WHERE kind <> 'pending'
                    ORDER BY rowid DESC LIMIT 1"""
                ).fetchone()
            return _receipt(row[0]) if row else None

    def pending_receipts(self) -> list[dto.ForgetReceipt]:
        with self.db.connection() as conn:
            return [
                _receipt(row[0])
                for row in conn.execute(
                    "SELECT body_json FROM receipts WHERE kind = 'pending' ORDER BY rowid",
                )
            ]

    def save_receipt(self, receipt: dto.ForgetReceipt) -> None:
        kind = receipt.operation if receipt.signature else "pending"
        with self.db.connection() as conn:
            written = conn.execute(
                """INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(receipt_id) DO UPDATE SET
                kind = excluded.kind, body_json = excluded.body_json,
                signature = excluded.signature,
                key_id = excluded.key_id, prev_hash = excluded.prev_hash
                WHERE receipts.kind = 'pending'""",
                (
                    receipt.id,
                    kind,
                    _stored_receipt(receipt),
                    receipt.signature,
                    receipt.signer.key_id,
                    receipt.prev_receipt_hash,
                ),
            )
            if written.rowcount and receipt.signature:
                conn.execute(
                    """INSERT INTO meta VALUES ('receipt_head', ?) ON CONFLICT(key)
                    DO UPDATE SET value = excluded.value""",
                    (receipt.id,),
                )


def _independent(row: Row) -> bool:
    return bool(
        row["root_kind"] != "derived"
        and row["parent_claim_id"] is None
        and not json.loads(row["relay_chain"])
    )


def _checkpoint(conn: Connection) -> None:
    if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
        raise RuntimeError("Erasure checkpoint did not complete")


def _count(conn: Connection, table: str, where: str, params: tuple[str, ...]) -> int:
    return int(conn.execute(f"SELECT count(*) FROM {table} WHERE {where}", params).fetchone()[0])  # noqa: S608


def _edges_where() -> str:
    return """src IN (
        SELECT value FROM json_each(?) UNION SELECT value FROM json_each(?)
        UNION SELECT value FROM json_each(?)
    ) OR judgment_hash IN (SELECT value FROM json_each(?)) OR dst IN (
        SELECT value FROM json_each(?) UNION SELECT value FROM json_each(?)
        UNION SELECT value FROM json_each(?)
    )"""


def _embeddings_where() -> str:
    return """(item_kind = 'claim' AND item_id IN (SELECT value FROM json_each(?)))
        OR (item_kind <> 'claim' AND item_id IN (SELECT value FROM json_each(?)))"""


def _outcomes_where() -> str:
    return """resolved_by IN (SELECT value FROM json_each(?))
        OR substr(outcome_id, 1, instr(outcome_id, ':') - 1) IN (SELECT value FROM json_each(?))"""
