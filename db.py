"""SQLite database layer (stdlib only, so a fresh clone needs only Docker).

Migrations are idempotent CREATE TABLE IF NOT EXISTS statements run on
startup and by the seed command; running them twice changes nothing.
"""
from __future__ import annotations

import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','teacher','student')),
    is_active INTEGER NOT NULL DEFAULT 1,
    is_verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS tokens (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL CHECK (kind IN ('verify','reset')),
    token TEXT UNIQUE NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS problems (
    id INTEGER PRIMARY KEY,
    teacher_id INTEGER REFERENCES users(id),
    title TEXT NOT NULL,
    statement TEXT NOT NULL,
    starter_code TEXT NOT NULL DEFAULT '',
    reference_solution TEXT NOT NULL DEFAULT '',
    compare_mode TEXT NOT NULL DEFAULT 'token',
    scoring TEXT NOT NULL DEFAULT 'partial',
    ai_weight REAL NOT NULL DEFAULT 0.2,
    published INTEGER NOT NULL DEFAULT 0,
    reference_ok INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS test_cases (
    id INTEGER PRIMARY KEY,
    problem_id INTEGER NOT NULL REFERENCES problems(id),
    stdin TEXT NOT NULL,
    expected TEXT NOT NULL,
    is_public INTEGER NOT NULL DEFAULT 0,
    points REAL NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY,
    teacher_id INTEGER REFERENCES users(id),
    title TEXT NOT NULL,
    access_code TEXT UNIQUE NOT NULL,
    starts_at TEXT NOT NULL DEFAULT '',
    ends_at TEXT NOT NULL DEFAULT '',
    duration_minutes INTEGER NOT NULL DEFAULT 60,
    results_released INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS test_problems (
    test_id INTEGER NOT NULL REFERENCES tests(id),
    problem_id INTEGER NOT NULL REFERENCES problems(id),
    PRIMARY KEY (test_id, problem_id)
);
CREATE TABLE IF NOT EXISTS enrollments (
    test_id INTEGER NOT NULL REFERENCES tests(id),
    student_id INTEGER NOT NULL REFERENCES users(id),
    joined_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (test_id, student_id)
);
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES users(id),
    problem_id INTEGER NOT NULL REFERENCES problems(id),
    test_id INTEGER REFERENCES tests(id),
    language TEXT NOT NULL,
    code TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','done')),
    verdict TEXT,
    passed INTEGER,
    total INTEGER,
    test_score REAL,
    ai_score REAL,
    final_score REAL,
    ai_assessment TEXT,
    flagged INTEGER NOT NULL DEFAULT 0,
    public_detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    judged_at TEXT
);
CREATE TABLE IF NOT EXISTS autosaves (
    student_id INTEGER NOT NULL REFERENCES users(id),
    problem_id INTEGER NOT NULL REFERENCES problems(id),
    language TEXT NOT NULL,
    code TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (student_id, problem_id)
);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    sent_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def db_path() -> str:
    url = os.environ.get("DATABASE_URL", "sqlite:////data/judge.db")
    if url.startswith("sqlite:////"):
        return "/" + url[len("sqlite:////"):]
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///"):]
    return url


def connect(path: str | None = None) -> sqlite3.Connection:
    p = path or db_path()
    if p != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()
