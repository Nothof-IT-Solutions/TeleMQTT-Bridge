"""Durable, paginated SIP call history shared by the worker and administration."""

import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote


PAGE_SIZE = 50
LOG = logging.getLogger(__name__)


def normalize_search(value):
    return unicodedata.normalize("NFKC", value).casefold()


def phone_digits(value):
    if not re.fullmatch(r"[+\d\s()./#*\-]+", value):
        return ""
    digits = re.sub(r"\D", "", value)
    return digits[2:] if digits.startswith("00") and len(digits) > 2 else digits


def timestamp(value):
    date = datetime.fromisoformat(value)
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return date.timestamp()


def search_columns(call):
    identities = [call.get("caller") or "", call.get("from_uri") or ""]
    headers = call.get("headers") or {}
    for name in ("from", "p-asserted-identity", "p-preferred-identity", "remote-party-id"):
        values = headers.get(name, [])
        identities.extend(values if isinstance(values, list) else [str(values)])
    numbers = []
    for identity in identities:
        numbers.append(phone_digits(identity.strip()))
        for user in re.findall(r"(?:sips?|tel):([^@;>?,\s]+)", identity, re.IGNORECASE):
            numbers.append(phone_digits(unquote(user)))
    try:
        started = timestamp(call["started_at"])
    except (KeyError, ValueError, TypeError):
        started = None
    return (started, normalize_search("\n".join(identities)),
            "\n".join(number for number in numbers if number))


def call_summary(call):
    if call is None:
        return None
    fields = ("event_id", "line_id", "line_name", "caller", "from_uri", "to_uri",
              "request_uri", "started_at", "ended_at", "status", "end_reason",
              "sip_status_code", "sip_reason")
    return {key: call[key] for key in fields if key in call}


def call_values(call):
    return (call["event_id"], call["line_id"], call["line_name"], call["status"],
            json.dumps(call_summary(call), ensure_ascii=False),
            json.dumps(call, ensure_ascii=False), *search_columns(call))


INSERT_CALL = """
INSERT INTO calls (event_id, line_id, line_name, status, summary, payload,
                   started_at_epoch, caller_search, phone_search)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

UPDATE_CALL = INSERT_CALL + """
ON CONFLICT(event_id) DO UPDATE SET
    line_id=excluded.line_id,
    line_name=excluded.line_name,
    status=excluded.status,
    summary=excluded.summary,
    payload=excluded.payload,
    started_at_epoch=excluded.started_at_epoch,
    caller_search=excluded.caller_search,
    phone_search=excluded.phone_search
"""

FINISH_CALL = """
UPDATE calls SET line_id=?, line_name=?, status=?, summary=?, payload=?,
                 started_at_epoch=?, caller_search=?, phone_search=?
WHERE event_id=?
"""


class CallHistory:
    def __init__(self, legacy_path):
        self.legacy_path = Path(legacy_path)
        self.path = self.legacy_path.with_name("call_history.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS calls (
                    sequence INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL UNIQUE,
                    line_id TEXT NOT NULL,
                    line_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    started_at_epoch REAL,
                    caller_search TEXT NOT NULL DEFAULT '',
                    phone_search TEXT NOT NULL DEFAULT ''
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS calls_line_sequence ON calls(line_id, sequence DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS calls_status ON calls(status)")
            self.migrate_search_columns(db)
            db.execute("CREATE INDEX IF NOT EXISTS calls_started ON calls(started_at_epoch)")
            db.execute("CREATE TABLE IF NOT EXISTS history_meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO history_meta VALUES ('deletion_revision', 0)")
            if not db.execute("SELECT 1 FROM history_meta WHERE key = 'legacy_imported'").fetchone():
                self.import_legacy(db)
                db.execute("INSERT INTO history_meta VALUES ('legacy_imported', 1)")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            with db:
                yield db

    def import_legacy(self, db):
        if not self.legacy_path.exists():
            return
        try:
            saved = json.loads(self.legacy_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        records = [
            call for line, call in saved.items()
            if isinstance(call, dict) and call.get("event_id") and call.get("line_id") == line
            and all(key in call for key in ("line_name", "status"))
        ]
        records.sort(key=lambda call: call.get("started_at", ""))
        db.executemany(INSERT_CALL + " ON CONFLICT(event_id) DO NOTHING",
                       [call_values(call) for call in records])

    def migrate_search_columns(self, db):
        columns = {row[1] for row in db.execute("PRAGMA table_info(calls)")}
        additions = {
            "started_at_epoch": "REAL",
            "caller_search": "TEXT NOT NULL DEFAULT ''",
            "phone_search": "TEXT NOT NULL DEFAULT ''",
        }
        missing = [name for name in additions if name not in columns]
        for name in missing:
            db.execute(f"ALTER TABLE calls ADD COLUMN {name} {additions[name]}")
        if missing:
            records = db.execute("SELECT event_id, payload FROM calls")
            db.executemany("""
                UPDATE calls SET started_at_epoch=?, caller_search=?, phone_search=? WHERE event_id=?
            """, ((*search_columns(json.loads(payload)), event_id) for event_id, payload in records))

    def save(self, call):
        with self.connection() as db:
            db.execute(UPDATE_CALL, call_values(call))

    def finish(self, call):
        # A call deleted during ringing must never be recreated by its later CANCEL.
        with self.connection() as db:
            values = call_values(call)
            return bool(db.execute(FINISH_CALL, (*values[1:], values[0])).rowcount)

    def recover_interrupted(self, ended_at):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            records = db.execute("SELECT payload FROM calls WHERE status = 'ringing'").fetchall()
            for (payload,) in records:
                call = json.loads(payload)
                call.update(status="ended", ended_at=ended_at, end_reason="app_restarted")
                values = call_values(call)
                db.execute(FINISH_CALL, (*values[1:], values[0]))

    def delete(self, line_id, event_id=None):
        with self.connection() as db:
            if event_id is None:
                deleted = db.execute("DELETE FROM calls WHERE line_id = ?", (line_id,)).rowcount
            else:
                deleted = db.execute("DELETE FROM calls WHERE line_id = ? AND event_id = ?",
                                     (line_id, event_id)).rowcount
            if deleted:
                db.execute("UPDATE history_meta SET value = value + 1 WHERE key = 'deletion_revision'")
        if deleted:
            self.remove_legacy_record(line_id, event_id)
        return deleted

    def remove_legacy_record(self, line_id, event_id):
        if not self.legacy_path.exists():
            return
        try:
            saved = json.loads(self.legacy_path.read_text(encoding="utf-8"))
            call = saved.get(line_id) if isinstance(saved, dict) else None
            if not isinstance(call, dict) or (event_id is not None and call.get("event_id") != event_id):
                return
            saved.pop(line_id)
            temporary = self.legacy_path.with_suffix(".history-delete.tmp")
            temporary.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.legacy_path)
        except (OSError, ValueError):
            LOG.warning("Der gelöschte Anruf konnte nicht aus der alten Migrationsdatei entfernt werden.")

    def deletion_revision(self):
        with self.connection() as db:
            return db.execute("SELECT value FROM history_meta WHERE key = 'deletion_revision'").fetchone()[0]

    def latest(self, line_ids):
        latest = {}
        with self.connection() as db:
            for line in line_ids:
                row = db.execute(
                    "SELECT payload FROM calls WHERE line_id = ? ORDER BY sequence DESC LIMIT 1",
                    (line,),
                ).fetchone()
                if row:
                    latest[line] = json.loads(row[0])
        return latest

    def get(self, line_id, event_id):
        with self.connection() as db:
            row = db.execute("SELECT payload FROM calls WHERE line_id = ? AND event_id = ?",
                             (line_id, event_id)).fetchone()
        return json.loads(row[0]) if row else None

    def page(self, line_id=None, page=1, search="", start=None, end=None):
        if start is not None and end is not None and start >= end:
            raise ValueError("Das Startdatum muss vor oder am Enddatum liegen.")
        clauses = []
        params = []
        if line_id:
            clauses.append("line_id = ?")
            params.append(line_id)
        if search.strip():
            query = normalize_search(search.strip())
            digits = phone_digits(query)
            if digits:
                clauses.append("(instr(caller_search, ?) > 0 OR instr(phone_search, ?) > 0)")
                params.extend((query, digits))
            else:
                clauses.append("instr(caller_search, ?) > 0")
                params.append(query)
        if start is not None:
            clauses.append("started_at_epoch >= ?")
            params.append(start)
        if end is not None:
            clauses.append("started_at_epoch < ?")
            params.append(end)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connection() as db:
            # One read transaction keeps the count and page consistent with concurrent calls.
            db.execute("BEGIN")
            lines = db.execute("""
                SELECT c.line_id, c.line_name, counts.total
                FROM (SELECT line_id, MAX(sequence) AS latest, COUNT(*) AS total
                      FROM calls GROUP BY line_id) AS counts
                JOIN calls AS c ON c.sequence = counts.latest
                ORDER BY c.line_name COLLATE NOCASE
            """).fetchall()
            grand_total = sum(row[2] for row in lines)
            total = db.execute("SELECT COUNT(*) FROM calls" + where, params).fetchone()[0]
            page_count = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
            page = min(max(1, page), page_count)
            offset = (page - 1) * PAGE_SIZE
            records = db.execute(
                "SELECT summary FROM calls" + where + " ORDER BY sequence DESC LIMIT ? OFFSET ?",
                (*params, PAGE_SIZE, offset),
            ).fetchall()
        return {
            "calls": [json.loads(row[0]) for row in records],
            "lines": [{"id": line, "name": name, "count": count} for line, name, count in lines],
            "total": total,
            "grand_total": grand_total,
            "page": page,
            "page_count": page_count,
            "page_size": PAGE_SIZE,
        }
