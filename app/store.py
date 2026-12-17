"""Single-process SQLite store. State and its public events commit together."""
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("synthesis")


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, state TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL, time TEXT NOT NULL,
                kind TEXT NOT NULL, message TEXT NOT NULL, details TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS attachments (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL,
                size INTEGER NOT NULL, mime_type TEXT NOT NULL, data BLOB NOT NULL, status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS provider_files (
                scope TEXT NOT NULL, attachment_id TEXT NOT NULL, file_id TEXT NOT NULL,
                PRIMARY KEY(scope, attachment_id)
            );
            CREATE INDEX IF NOT EXISTS event_session ON events(session_id,id);
        """)

    def get(self, session_id):
        row = self.db.execute("SELECT state FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise KeyError(session_id)
        return json.loads(row[0])

    def all(self):
        return [json.loads(r[0]) for r in self.db.execute("SELECT state FROM sessions")]

    def save(self, state, events=()):
        state["updated_at"] = now()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?)",
                            (state["id"], json.dumps(state)))
            for kind, message, details in events:
                self.db.execute("INSERT INTO events(session_id,time,kind,message,details) VALUES (?,?,?,?,?)",
                                (state["id"], now(), kind, message, json.dumps(details)))
        for kind, message, details in events:
            log.info(json.dumps({"session": state["id"], "event": kind, "message": message, **details}))

    def events(self, session_id, after=0, limit=500):
        rows = self.db.execute(
            "SELECT * FROM events WHERE session_id=? AND id>? ORDER BY id LIMIT ?",
            (session_id, after, limit))
        return [{**dict(r), "details": json.loads(r["details"])} for r in rows]

    def close(self):
        self.db.close()
