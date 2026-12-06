"""Last-write-wins facts over the same successfully extracted claims as the ledger."""

from second_thought.application.use_cases.read_beliefs import BaselineFact
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger


class SQLiteBaseline:
    def __init__(self, database: SQLiteDatabase, ledger: SQLiteLedger) -> None:
        self._database = database
        self._ledger = ledger

    def project(self, subject: str, attribute: str) -> None:
        """Choose the latest recorded assertion and count mentions of its value.

        At equal transaction times, the later appended event wins. Claim IDs
        break ties within an event. Keys and claim references keep values sealed.
        """
        with self._database.connection() as connection:
            connection.execute(
                "DELETE FROM baseline_facts WHERE subject_id = ? AND attribute = ?",
                (subject, attribute),
            )
            connection.execute(
                """INSERT INTO baseline_facts(subject_id, attribute, scope_kind, scope_ref,
                    claim_id, n_mentions)
                WITH ranked AS (
                    SELECT c.subject_id, c.attribute, c.scope_kind, coalesce(c.scope_ref, '') scope,
                        c.claim_id,
                        count(*) OVER (
                            PARTITION BY c.scope_kind, c.scope_ref, c.value_key
                        ) mentions,
                        row_number() OVER (
                            PARTITION BY c.scope_kind, c.scope_ref
                            ORDER BY c.recorded_at DESC, e.rowid DESC, c.claim_id DESC
                        ) position
                    FROM claims c JOIN events e ON e.event_id = c.event_id
                    JOIN deks d ON d.dek_id = c.dek_id
                    WHERE c.subject_id = ? AND c.attribute = ? AND c.polarity = 1
                        AND c.status = 'active' AND e.status = 'extracted'
                )
                SELECT subject_id, attribute, scope_kind, scope, claim_id, mentions
                FROM ranked WHERE position = 1""",
                (subject, attribute),
            )

    def fact(self, subject: str, attribute: str) -> BaselineFact | None:
        """Return the latest slot value and naive confidence 1-0.5^mentions."""
        with self._database.connection() as connection:
            row = connection.execute(
                """SELECT c.*, f.n_mentions FROM baseline_facts f
                JOIN claims c ON c.claim_id = f.claim_id JOIN deks d ON d.dek_id = c.dek_id
                JOIN events e ON e.event_id = c.event_id
                WHERE f.subject_id = ? AND f.attribute = ? AND e.status = 'extracted'
                ORDER BY c.recorded_at DESC, e.rowid DESC, c.claim_id DESC LIMIT 1""",
                (subject, attribute),
            ).fetchone()
            if row is None:
                return None
            claim = self._ledger.read_claim(row)
        mentions = row["n_mentions"]
        return BaselineFact(
            value=claim.value,
            event_id=claim.event_id,
            recorded_at=claim.recorded_at,
            mentions=mentions,
            confidence=1 - 0.5**mentions,
        )
