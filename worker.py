"""Judge worker: polls the submission queue and judges one by one.

Runs in its own container with no outbound network (docker-compose
'worker' service on the internal network), so student code cannot reach
the internet. Each run still gets a fresh temp dir + time/output/
memory/process limits from app.judge.
"""
from __future__ import annotations

import json
import sqlite3
import time

from . import ai_judge
from .db import connect, migrate
from .judge import TestCase, final_score, judge_submission


def judge_one(conn: sqlite3.Connection, submission_id: int) -> bool:
    sub = conn.execute(
        "SELECT * FROM submissions WHERE id=?", (submission_id,)).fetchone()
    if sub is None:
        return False
    problem = conn.execute(
        "SELECT * FROM problems WHERE id=?", (sub["problem_id"],)).fetchone()
    rows = conn.execute(
        "SELECT * FROM test_cases WHERE problem_id=? ORDER BY id",
        (sub["problem_id"],)).fetchall()
    cases = [TestCase(r["stdin"], r["expected"], bool(r["is_public"]),
                      r["points"]) for r in rows]
    conn.execute("UPDATE submissions SET status='running' WHERE id=?",
                 (submission_id,))
    conn.commit()
    result = judge_submission(
        sub["language"], sub["code"], cases,
        scoring=problem["scoring"], compare_mode=problem["compare_mode"])
    assessment = ai_judge.assess(
        sub["code"], problem["statement"], result.verdict.value)
    conn.execute(
        """UPDATE submissions SET status='done', verdict=?, passed=?,
           total=?, test_score=?, ai_score=?, final_score=?,
           ai_assessment=?, flagged=?, public_detail=?,
           judged_at=datetime('now') WHERE id=?""",
        (result.verdict.value, result.passed, result.total, result.score,
         assessment["score"],
         final_score(result.score, assessment["score"],
                     problem["ai_weight"]),
         json.dumps(assessment),
         1 if (assessment["hard_coded"] or assessment["suspicious"]) else 0,
         json.dumps(result.student_view()["public_cases"]),
         submission_id))
    conn.commit()
    return True


def process_queue(conn: sqlite3.Connection) -> int:
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM submissions WHERE status='queued' ORDER BY id")]
    for sid in ids:
        judge_one(conn, sid)
    return len(ids)


def main() -> None:
    conn = connect()
    migrate(conn)
    print("worker: polling submission queue", flush=True)
    while True:
        try:
            if process_queue(conn) == 0:
                time.sleep(1)
        except Exception as exc:  # keep the worker alive on one bad row
            print(f"worker error: {exc}", flush=True)
            time.sleep(2)


if __name__ == "__main__":
    main()
