"""Everything Capy knows, in one SQLite file on the Sprite's durable disk. It is still there after a sleep."""

from __future__ import annotations

import sqlite3
from pathlib import Path

TABLES = """
CREATE TABLE IF NOT EXISTS visits (
  id TEXT PRIMARY KEY, day TEXT, title TEXT, clinician TEXT, summary TEXT, step TEXT, problem TEXT,
  audio TEXT, audio_type TEXT, box_link TEXT, added_by TEXT, added_at TEXT);
CREATE TABLE IF NOT EXISTS utterances (
  visit TEXT, n INTEGER, speaker INTEGER, who TEXT, clinician INTEGER, start REAL, end REAL, text TEXT, words TEXT,
  PRIMARY KEY (visit, n));
CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY, visit TEXT, n INTEGER, kind TEXT, title TEXT, detail TEXT, medicine TEXT,
  repeats TEXT, due TEXT, urgent INTEGER, quote TEXT, start REAL, end REAL, set_aside TEXT);
CREATE TABLE IF NOT EXISTS ticks (note TEXT, day TEXT, who TEXT, at TEXT, PRIMARY KEY (note, day));
CREATE TABLE IF NOT EXISTS mixed (
  id TEXT PRIMARY KEY, topic TEXT, why TEXT, question TEXT, sorted_by TEXT,
  newer TEXT, newer_quote TEXT, newer_start REAL, newer_end REAL,
  earlier TEXT, earlier_quote TEXT, earlier_start REAL, earlier_end REAL);
CREATE TABLE IF NOT EXISTS questions (id TEXT PRIMARY KEY, text TEXT, who TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS looks (
  id TEXT PRIMARY KEY, at TEXT, who TEXT, who_id TEXT, action TEXT, target TEXT, ip TEXT, agent TEXT,
  sent INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS briefs (day TEXT PRIMARY KEY, text TEXT, audio TEXT, made_at TEXT);
CREATE TABLE IF NOT EXISTS passages (
  visit TEXT, n INTEGER, text TEXT, who TEXT, clinician INTEGER, day TEXT, PRIMARY KEY (visit, n));
CREATE TABLE IF NOT EXISTS picked_up (file TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS facts (name TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.folder = folder
        with self._open() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(TABLES)

    def rows(self, sql: str, *values) -> list[dict]:
        with self._open() as db:
            return [dict(row) for row in db.execute(sql, values)]

    def row(self, sql: str, *values) -> dict | None:
        return next(iter(self.rows(sql, *values)), None)

    def run(self, sql: str, *values) -> None:
        with self._open() as db:
            db.execute(sql, values)

    def put(self, table: str, *records: dict) -> None:
        """Insert records, replacing any with the same key. Table and column names only ever come from this code."""
        with self._open() as db:
            for record in records:
                columns, marks = ", ".join(record), ", ".join("?" * len(record))
                db.execute(f"INSERT OR REPLACE INTO {table} ({columns}) VALUES ({marks})", tuple(record.values()))

    def fact(self, name: str) -> str | None:
        found = self.row("SELECT value FROM facts WHERE name = ?", name)
        return found["value"] if found else None

    def _open(self) -> sqlite3.Connection:
        # The web service and the morning job can both be writing, so wait for each other.
        db = sqlite3.connect(self.folder / "household.db", timeout=15, factory=_Closing)
        db.row_factory = sqlite3.Row
        return db


class _Closing(sqlite3.Connection):
    """sqlite3 commits at the end of a `with` block but leaves the file open. This closes it too."""

    def __exit__(self, *error) -> bool:
        try:
            return super().__exit__(*error)
        finally:
            self.close()
