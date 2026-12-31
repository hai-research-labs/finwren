"""The one place that stores data belonging to visitors (SQLite).

Rules, so that adding accounts later changes no data layout:

- Every row carries `tenant_id` and `user_id`.
- Every method that reads or deletes a visitor's rows takes the `Tenant` and
  filters by it. No other module opens the database, so no query can forget
  the filter, and moving to another database later changes this module only.
- `MIGRATIONS` only grows, and a migration only adds (tables, columns,
  indexes). An older release can then still run on a newer database after a
  rollback. The file is copied before each migration.

The first table, `requests`, is the meter: one row for each accepted request,
with what it cost. It holds no question or answer text. `help_questions` holds the text
of questions to the help chat, which are about the product, so that we see what it cannot
answer; they are deleted after a while, and with the visitor's other data.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from finsight.ops.identity import Tenant

log = logging.getLogger(__name__)

MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE requests (
        id INTEGER PRIMARY KEY,
        at REAL NOT NULL,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        channel TEXT NOT NULL,
        action TEXT NOT NULL,
        outcome TEXT NOT NULL,
        reason TEXT,
        run_id TEXT,
        source TEXT NOT NULL,
        small_model TEXT,
        small_model_ms INTEGER NOT NULL,
        small_prompt_tokens INTEGER NOT NULL,
        small_output_tokens INTEGER NOT NULL,
        large_model TEXT,
        large_prompt_tokens INTEGER NOT NULL,
        large_output_tokens INTEGER NOT NULL,
        total_ms INTEGER NOT NULL,
        release TEXT NOT NULL
    );
    CREATE INDEX requests_by_tenant ON requests (tenant_id, at);
    CREATE INDEX requests_by_time ON requests (at);
    """,
    """
    ALTER TABLE requests ADD COLUMN large_cost_usd REAL NOT NULL DEFAULT 0;
    CREATE TABLE help_questions (
        id INTEGER PRIMARY KEY,
        at REAL NOT NULL,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        question TEXT NOT NULL,
        kind TEXT NOT NULL,
        reason TEXT,
        answer TEXT NOT NULL,
        links TEXT NOT NULL
    );
    CREATE INDEX help_by_tenant ON help_questions (tenant_id);
    CREATE INDEX help_by_time ON help_questions (at);
    CREATE TABLE switches (name TEXT PRIMARY KEY, is_on INTEGER NOT NULL);
    """,
)

# check: our own tests of a release. admin: the operator's page.
Channel = Literal["web", "mcp", "check", "admin"]
# help: a question about the product. Briefs and screens join these later.
Action = Literal["question", "search", "add_company", "help"]
# running: not ended yet. interrupted: the server stopped while it was running, so
# what it had used by then is not known. stopped: by the visitor.
Outcome = Literal[
    "running",
    "answered",
    "declined",
    "failed",
    "busy",
    "rate_limited",
    "stopped",
    "interrupted",
]
# new: this request ran the work. shared: it joined a run another request had
# started. stored: the answer came from the cache. none: no answer was made.
Source = Literal["new", "shared", "stored", "none"]


@dataclass(frozen=True)
class RequestRow:
    """One metered request. The cost fields are filled only on the request that
    caused the cost (source "new"), so a plain sum over rows is the true total."""

    channel: Channel
    action: Action
    outcome: Outcome
    source: Source
    total_ms: int
    release: str
    reason: str | None = None
    run_id: str | None = None  # links shared requests to the run that served them
    small_model: str | None = None
    small_model_ms: int = 0
    small_prompt_tokens: int = 0
    small_output_tokens: int = 0
    large_model: str | None = None  # of an outside provider: the help chat, later the agent
    large_prompt_tokens: int = 0
    large_output_tokens: int = 0
    large_cost_usd: float = 0.0


@dataclass(frozen=True)
class HelpRow:
    """One question to the help chat and what it was given (finsight.help.bot.Reply)."""

    question: str
    kind: str
    reason: str | None
    answer: str
    links: str  # the addresses, one a line


# The questions of visitors, by the page or by their own assistant.
_VISITORS = "action = 'question' AND channel IN ('web', 'mcp')"
# So that a flood of questions cannot fill the disk before they are deleted by age.
MAX_HELP_ROWS = 20_000


class Store:
    def __init__(self, path: Path | None = None) -> None:
        """`path` None: in memory, for tests and local runs without a state folder."""
        self._path = path
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        # One connection behind a lock: writes are short and one process serves the app.
        self._db = sqlite3.connect(
            str(path) if path else ":memory:", check_same_thread=False, isolation_level=None
        )
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._migrate()

    def _migrate(self) -> None:
        version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
        if version > len(MIGRATIONS):
            log.warning("database is newer (v%d) than this release; using it as is", version)
            return
        if 0 < version < len(MIGRATIONS) and self._path is not None:
            backup = self._path.with_name(f"{self._path.name}.v{version}.bak")
            backup.unlink(missing_ok=True)
            self._db.execute("VACUUM INTO ?", (str(backup),))
            log.info("database copied to %s before migration", backup)
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            # The schema change and its version number are committed together.
            self._db.executescript(f"BEGIN; {script}; PRAGMA user_version = {number}; COMMIT;")

    def wait_at_most(self, ms: int) -> None:
        """How long a call waits for another process that is using the database."""
        with self._lock:
            self._db.execute(f"PRAGMA busy_timeout = {int(ms)}")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add_request(self, tenant: Tenant, row: RequestRow, at: float | None = None) -> int:
        """Write a request and return the id of its row."""
        values: dict[str, Any] = {
            "at": time.time() if at is None else at,
            "tenant_id": tenant.tenant_id,
            "user_id": tenant.user_id,
            **asdict(row),
        }
        columns = ", ".join(values)
        marks = ", ".join(f":{name}" for name in values)
        with self._lock:
            cursor = self._db.execute(f"INSERT INTO requests ({columns}) VALUES ({marks})", values)
        return int(cursor.lastrowid or 0)

    def update_request(self, row_id: int, row: RequestRow) -> None:
        """Complete a row. The ids are not touched, and a visitor who has deleted their
        data in the meantime stays deleted."""
        values = asdict(row)
        changes = ", ".join(f"{name} = :{name}" for name in values if name != "run_id")
        with self._lock:
            self._db.execute(
                f"UPDATE requests SET {changes},"
                " run_id = CASE tenant_id WHEN 'deleted' THEN NULL ELSE :run_id END"
                " WHERE id = :id",
                {**values, "id": row_id},
            )

    def close_interrupted(self) -> int:
        """Mark the requests that were running when the server last stopped."""
        with self._lock:
            cursor = self._db.execute(
                "UPDATE requests SET outcome = 'interrupted' WHERE outcome = 'running'"
            )
            return cursor.rowcount

    def add_help_question(self, tenant: Tenant, row: HelpRow) -> None:
        with self._lock:
            cursor = self._db.execute(
                "INSERT INTO help_questions"
                " (at, tenant_id, user_id, question, kind, reason, answer, links)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    time.time(),
                    tenant.tenant_id,
                    tenant.user_id,
                    row.question,
                    row.kind,
                    row.reason,
                    row.answer,
                    row.links,
                ),
            )
            self._db.execute(
                "DELETE FROM help_questions WHERE id <= ?",
                ((cursor.lastrowid or 0) - MAX_HELP_ROWS,),
            )

    def visitor_outcomes(self) -> list[dict[str, Any]]:
        """How the questions of all visitors ended, for the public page. Holds no ids, and
        leaves out our own tests and the operator's page."""
        with self._lock:
            rows = self._db.execute(
                f"""
                SELECT outcome, reason, COUNT(*) AS questions, MIN(at) AS first
                FROM requests WHERE {_VISITORS} GROUP BY outcome, reason
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def visitor_waits(self, since: float) -> list[dict[str, Any]]:
        """Each question of a visitor that was answered or declined: when, how long it took,
        and whether the model worked on it, also when it joined the run of another request."""
        with self._lock:
            rows = self._db.execute(
                f"""
                SELECT at, outcome, source, total_ms, small_model_ms,
                       small_model_ms > 0 OR (source = 'shared' AND EXISTS (
                           SELECT 1 FROM requests AS run WHERE run.at >= :since - 3600
                           AND run.run_id = requests.run_id AND run.small_model_ms > 0
                       )) AS by_model
                FROM requests
                WHERE {_VISITORS} AND outcome IN ('answered', 'declined') AND at >= :since
                """,
                {"since": since},
            ).fetchall()
        return [dict(r) for r in rows]

    def usage(self, tenant: Tenant) -> dict[str, int]:
        """What one tenant has used."""
        with self._lock:
            row = self._db.execute(
                """
                SELECT COUNT(*) AS requests,
                       COALESCE(SUM(outcome = 'answered'), 0) AS answered,
                       COALESCE(SUM(outcome = 'declined'), 0) AS declined,
                       COALESCE(SUM(small_model_ms), 0) AS small_model_ms
                FROM requests WHERE tenant_id = ?
                """,
                (tenant.tenant_id,),
            ).fetchone()
        return dict(row)

    def delete_tenant(self, tenant: Tenant) -> int:
        """Remove one tenant from everything stored. Returns the number of rows.

        Meter rows hold no content, only cost, so they stay in the totals without
        the ids. Tables that hold a visitor's content must delete their rows here."""
        with self._lock:
            cursor = self._db.execute(
                "UPDATE requests SET tenant_id = 'deleted', user_id = 'deleted', run_id = NULL"
                " WHERE tenant_id = ?",
                (tenant.tenant_id,),
            )
            self._db.execute("DELETE FROM help_questions WHERE tenant_id = ?", (tenant.tenant_id,))
            return cursor.rowcount

    def delete_older_than(self, days: int) -> int:
        with self._lock:
            cursor = self._db.execute(
                "DELETE FROM requests WHERE at < ?", (time.time() - days * 86_400,)
            )
            return cursor.rowcount

    def help_questions(self, limit: int = 300) -> list[dict[str, Any]]:
        """The last questions of all visitors, for the operator. Holds no ids."""
        with self._lock:
            rows = self._db.execute(
                "SELECT at, question, kind, reason, answer, links FROM help_questions"
                " ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def help_use(self, since: float) -> list[dict[str, Any]]:
        """Questions to the help chat and what they cost, by channel and result."""
        with self._lock:
            rows = self._db.execute(
                """
                SELECT channel, COALESCE(reason, outcome) AS result, COUNT(*) AS questions,
                       SUM(large_cost_usd) AS usd
                FROM requests WHERE action = 'help' AND at >= ?
                GROUP BY channel, result ORDER BY channel, questions DESC
                """,
                (since,),
            ).fetchall()
        return [dict(r) for r in rows]

    def is_on(self, name: str) -> bool:
        """Something the operator can switch off while the app runs. On until then."""
        with self._lock:
            row = self._db.execute("SELECT is_on FROM switches WHERE name = ?", (name,)).fetchone()
        return row is None or bool(row[0])

    def turn(self, name: str, on: bool) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO switches VALUES (?, ?)", (name, int(on)))

    def delete_help_older_than(self, days: int) -> int:
        with self._lock:
            cursor = self._db.execute(
                "DELETE FROM help_questions WHERE at < ?", (time.time() - days * 86_400,)
            )
            return cursor.rowcount

    def cost_report(self, days: int = 30) -> list[dict[str, Any]]:
        """Measured use per channel, action and source over all tenants, for the operator
        (finsight.ops.usage_report). Holds no tenant ids; not served by the API."""
        with self._lock:
            rows = self._db.execute(
                """
                SELECT channel, action, source,
                       COUNT(*) AS requests,
                       COUNT(DISTINCT tenant_id) AS tenants,
                       SUM(outcome = 'interrupted') AS interrupted,
                       SUM(small_model_ms) / 1000.0 AS small_model_s,
                       SUM(small_prompt_tokens) AS small_prompt_tokens,
                       SUM(small_output_tokens) AS small_output_tokens,
                       SUM(large_prompt_tokens) AS large_prompt_tokens,
                       SUM(large_output_tokens) AS large_output_tokens,
                       SUM(large_cost_usd) AS large_cost_usd
                FROM requests WHERE at >= ?
                GROUP BY channel, action, source ORDER BY channel, action, source
                """,
                (time.time() - days * 86_400,),
            ).fetchall()
        return [dict(r) for r in rows]
