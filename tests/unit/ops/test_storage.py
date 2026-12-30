"""One tenant's rows are never visible to, or deleted by, another."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from finsight.ops import storage
from finsight.ops.identity import Tenant
from finsight.ops.storage import HelpRow, RequestRow, Store

A, B = Tenant("a", "a"), Tenant("b", "b")
ROW = RequestRow(
    channel="web", action="question", outcome="answered", source="new", total_ms=21_000,
    release="dev", small_model="m", small_model_ms=20_000,
)  # fmt: skip


def test_tenants_are_separate() -> None:
    store = Store()
    store.add_request(A, ROW)
    store.add_request(A, ROW)
    store.add_request(B, ROW)
    assert store.usage(A)["requests"] == 2
    assert store.usage(B) == {
        "requests": 1, "answered": 1, "declined": 0, "small_model_ms": 20_000,
    }  # fmt: skip
    assert store.delete_tenant(A) == 2
    assert store.usage(A)["requests"] == 0
    assert store.usage(B)["requests"] == 1
    # The cost stays in the operator's totals, linked to nobody.
    [line] = store.cost_report()
    assert (line["requests"], line["small_model_s"]) == (3, 60.0)


def test_rows_survive_a_restart_and_old_ones_are_deleted(tmp_path: Path) -> None:
    path = tmp_path / "state" / "finsight.db"
    store = Store(path)
    store.add_request(A, ROW)
    store.add_request(A, ROW, at=0.0)
    store.close()
    store = Store(path)
    assert store.usage(A)["requests"] == 2
    assert store.delete_older_than(400) == 1
    assert store.usage(A)["requests"] == 1


def test_cost_report_has_no_ids() -> None:
    store = Store()
    store.add_request(A, ROW)
    store.add_request(B, ROW)
    [line] = store.cost_report()
    assert (line["requests"], line["tenants"], line["small_model_s"]) == (2, 2, 40.0)
    assert not {"tenant_id", "user_id"} & set(line)


def test_migration_copies_the_file_first_and_old_release_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "finsight.db"
    old = Store(path)
    old.add_request(A, ROW)
    old.close()

    with monkeypatch.context() as m:
        added = "ALTER TABLE requests ADD COLUMN note TEXT"
        m.setattr(storage, "MIGRATIONS", (*storage.MIGRATIONS, added))
        new = Store(path)
        assert new.usage(A)["requests"] == 1
        new.close()
    backup = sqlite3.connect(tmp_path / f"finsight.db.v{len(storage.MIGRATIONS)}.bak")
    assert backup.execute("SELECT COUNT(*) FROM requests").fetchone() == (1,)
    backup.close()

    rolled_back = Store(path)  # knows the versions before it only
    rolled_back.add_request(A, ROW)
    assert rolled_back.usage(A)["requests"] == 2


def test_failed_migration_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "finsight.db"
    Store(path).close()
    broken = "CREATE TABLE extra (id INTEGER); CREATE TABLE requests (id INTEGER)"
    with monkeypatch.context() as m:
        m.setattr(storage, "MIGRATIONS", (*storage.MIGRATIONS, broken))
        with pytest.raises(sqlite3.OperationalError):
            Store(path)
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone() == (len(storage.MIGRATIONS),)
    assert db.execute("SELECT name FROM sqlite_master WHERE name = 'extra'").fetchone() is None


def _asked(path: Path) -> list[tuple[str, str]]:
    db = sqlite3.connect(path)
    found = db.execute("SELECT tenant_id, question FROM help_questions ORDER BY id").fetchall()
    db.close()
    return found


def test_a_database_of_the_release_before_gets_the_help_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "finsight.db"
    with monkeypatch.context() as m:
        m.setattr(storage, "MIGRATIONS", storage.MIGRATIONS[:1])
        Store(path).close()
    db = sqlite3.connect(path)  # a row as that release writes it
    db.execute(
        "INSERT INTO requests VALUES (1, 1, 'a', 'a', 'web', 'question', 'answered', NULL, NULL,"
        " 'new', 'm', 5, 1, 1, NULL, 0, 0, 9, 'old')"
    )
    db.commit()
    db.close()
    store = Store(path)
    store.add_help_question(A, HelpRow("Is it free?", "answer", None, "Yes. [1]", "/"))
    assert store.usage(A)["requests"] == 1
    assert store.cost_report(100_000)[0]["large_cost_usd"] == 0
    assert _asked(path) == [("a", "Is it free?")]


def test_help_questions_go_with_the_visitor_and_with_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "finsight.db"
    store = Store(path)
    row = HelpRow("Is it free?", "answer", None, "Yes. [1]", "/")
    store.add_help_question(A, row)
    store.add_help_question(B, row)
    store.delete_tenant(A)
    assert _asked(path) == [("b", "Is it free?")]
    assert store.delete_help_older_than(1) == 0
    with monkeypatch.context() as m:
        later = time.time() + 2 * 86_400
        m.setattr(time, "time", lambda: later)
        assert store.delete_help_older_than(1) == 1
    # A flood of questions cannot fill the disk.
    monkeypatch.setattr(storage, "MAX_HELP_ROWS", 3)
    for n in range(5):
        store.add_help_question(A, HelpRow(f"q{n}", "sections", "off", "", ""))
    assert [q for _, q in _asked(path)] == ["q2", "q3", "q4"]


def test_a_switch_is_on_until_it_is_turned_off_and_stays_so(tmp_path: Path) -> None:
    store = Store(tmp_path / "s.db")
    assert store.is_on("help_model")
    store.turn("help_model", False)
    assert not Store(tmp_path / "s.db").is_on("help_model")  # after a restart
    assert store.is_on("another")
    store.turn("help_model", True)
    assert store.is_on("help_model")


def test_the_last_help_questions_come_first_and_without_ids(tmp_path: Path) -> None:
    store = Store(tmp_path / "s.db")
    for n in range(3):
        store.add_help_question(A, HelpRow(f"q{n}", "sections", "not_found", "", ""))
    rows = store.help_questions(limit=2)
    assert [r["question"] for r in rows] == ["q2", "q1"]
    assert set(rows[0]) == {"at", "question", "kind", "reason", "answer", "links"}
