"""Tests for the judge core. Run: python -m pytest tests/ -q
(or plain: python tests/test_judge.py)"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.judge import (TestCase, Verdict, final_score, judge_submission,
                       outputs_match, run_one)

ADD = "a, b = map(int, input().split())\nprint(a + b)\n"
CASES = [TestCase("2 3\n", "5\n", is_public=True),
         TestCase("100 200\n", "300\n")]  # hidden


def test_compare_modes():
    assert outputs_match("5 \n", "5", "token")
    assert not outputs_match("5 \n", "5", "exact")
    assert outputs_match("3.14159265", "3.1415926", "float")
    assert not outputs_match("1 2", "1 3", "token")


def test_accepted_and_scoring():
    r = judge_submission("python", ADD, CASES)
    assert r.verdict is Verdict.ACCEPTED and r.score == 100.0
    r = judge_submission("python", "print(0)\n", CASES)
    assert r.verdict is Verdict.WRONG_ANSWER and r.score == 0.0
    half = judge_submission(
        "python", "print(5 if input().startswith('2') else 0)\n", CASES)
    assert half.score == 50.0
    aon = judge_submission(
        "python", "print(5 if input().startswith('2') else 0)\n", CASES,
        scoring="all_or_nothing")
    assert aon.score == 0.0


def test_hidden_case_never_leaks():
    r = judge_submission("python", "print(0)\n", CASES)
    view = json.dumps(r.student_view())
    assert "100 200" not in view and "300" not in view


def test_verdicts_python():
    assert run_one("python", "while True: pass\n",
                   CASES[0], time_limit_s=0.5).verdict is Verdict.TIME_LIMIT
    assert run_one("python", "raise ValueError('x')\n",
                   CASES[0]).verdict is Verdict.RUNTIME_ERROR
    assert run_one("python", "print('x' * 2_000_000)\n",
                   CASES[0]).verdict is Verdict.OUTPUT_LIMIT


def test_final_score_ai_unavailable():
    assert final_score(80, None, 0.3) == 80
    assert final_score(80, 50, 0.2) == 74.0


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All judge-core tests passed.")
