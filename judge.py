"""Core judging logic for the Online Code Judge Platform (Assignment 2).

Pure-stdlib so the project runs from a fresh clone with only Docker.
Execution here is the *runner abstraction*: each run gets a fresh temp
directory, a hard time limit, an output cap and (on POSIX) CPU/memory
rlimits. In docker-compose the worker runs in its own container with no
network route to student code; per-run sandbox containers are layered on
top of this same interface (see README, "Known limitations").
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from enum import Enum


class Verdict(str, Enum):
    ACCEPTED = "Accepted"
    WRONG_ANSWER = "Wrong Answer"
    COMPILATION_ERROR = "Compilation Error"
    RUNTIME_ERROR = "Runtime Error"
    TIME_LIMIT = "Time Limit Exceeded"
    MEMORY_LIMIT = "Memory Limit Exceeded"
    OUTPUT_LIMIT = "Output Limit Exceeded"
    INTERNAL_ERROR = "Internal Error"


@dataclass
class TestCase:
    stdin: str
    expected: str
    is_public: bool = False
    points: float = 1.0


@dataclass
class CaseResult:
    verdict: Verdict
    is_public: bool
    points_earned: float = 0.0
    # Only ever filled for public cases; hidden data must never leak.
    stdout: str | None = None
    stderr: str | None = None


@dataclass
class SubmissionResult:
    verdict: Verdict
    passed: int
    total: int
    score: float  # 0..100, test-case part only
    cases: list[CaseResult] = field(default_factory=list)

    def student_view(self) -> dict:
        """What a student may see: verdict + counts, public output only."""
        return {
            "verdict": self.verdict.value,
            "passed": self.passed,
            "total": self.total,
            "score": self.score,
            "public_cases": [
                {"verdict": c.verdict.value, "stdout": c.stdout, "stderr": c.stderr}
                for c in self.cases if c.is_public
            ],
        }


def normalize(text: str, mode: str = "token") -> str:
    if mode == "exact":
        return text.replace("\r\n", "\n").rstrip("\n")
    if mode == "token":  # whitespace-insensitive token comparison
        return " ".join(text.split())
    if mode == "float":  # handled in outputs_match
        return text.strip()
    raise ValueError(f"unknown compare mode: {mode}")


def outputs_match(actual: str, expected: str, mode: str = "token",
                  eps: float = 1e-6) -> bool:
    if mode == "float":
        a, e = actual.split(), expected.split()
        if len(a) != len(e):
            return False
        for x, y in zip(a, e):
            try:
                if abs(float(x) - float(y)) > eps:
                    return False
            except ValueError:
                if x != y:
                    return False
        return True
    return normalize(actual, mode) == normalize(expected, mode)


LANGUAGES = {
    "python": {"file": "solution.py", "compile": None,
               "run": [sys.executable, "solution.py"]},
    "cpp": {"file": "solution.cpp",
            "compile": ["g++", "-O2", "-std=c++17", "-o", "solution", "solution.cpp"],
            "run": ["./solution"]},
    "java": {"file": "Main.java", "compile": ["javac", "Main.java"],
             "run": ["java", "Main"]},
}


def _limits(memory_mb: int):
    def apply():  # POSIX only; called in the child before exec
        import resource
        resource.setrlimit(resource.RLIMIT_AS,
                           (memory_mb * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
        resource.setrlimit(resource.RLIMIT_FSIZE, (10 * 1024 * 1024,) * 2)
    return apply if os.name == "posix" else None


def run_one(language: str, code: str, case: TestCase,
            time_limit_s: float = 2.0, memory_mb: int = 256,
            output_limit: int = 1_000_000,
            compare_mode: str = "token") -> CaseResult:
    lang = LANGUAGES.get(language)
    if lang is None:
        return CaseResult(Verdict.INTERNAL_ERROR, case.is_public)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, lang["file"]), "w") as f:
                f.write(code)
            if lang["compile"]:
                comp = subprocess.run(lang["compile"], cwd=tmp,
                                      capture_output=True, text=True,
                                      timeout=30)
                if comp.returncode != 0:
                    return CaseResult(
                        Verdict.COMPILATION_ERROR, case.is_public,
                        stderr=comp.stderr[:4000] if case.is_public else None)
            try:
                proc = subprocess.run(
                    lang["run"], cwd=tmp, input=case.stdin,
                    capture_output=True, text=True, timeout=time_limit_s,
                    preexec_fn=_limits(memory_mb),
                    env={"PATH": os.environ.get("PATH", "")})
            except subprocess.TimeoutExpired:
                return CaseResult(Verdict.TIME_LIMIT, case.is_public)
            if len(proc.stdout) > output_limit:
                return CaseResult(Verdict.OUTPUT_LIMIT, case.is_public)
            if proc.returncode != 0:
                verdict = (Verdict.MEMORY_LIMIT
                           if "MemoryError" in proc.stderr
                           or "bad_alloc" in proc.stderr
                           else Verdict.RUNTIME_ERROR)
                return CaseResult(
                    verdict, case.is_public,
                    stderr=proc.stderr[:4000] if case.is_public else None)
            ok = outputs_match(proc.stdout, case.expected, compare_mode)
            return CaseResult(
                Verdict.ACCEPTED if ok else Verdict.WRONG_ANSWER,
                case.is_public,
                points_earned=case.points if ok else 0.0,
                stdout=proc.stdout[:4000] if case.is_public else None)
    except Exception:
        return CaseResult(Verdict.INTERNAL_ERROR, case.is_public)


def judge_submission(language: str, code: str, cases: list[TestCase],
                     scoring: str = "partial", **kw) -> SubmissionResult:
    results = [run_one(language, code, c, **kw) for c in cases]
    passed = sum(1 for r in results if r.verdict is Verdict.ACCEPTED)
    total_points = sum(c.points for c in cases) or 1.0
    earned = sum(r.points_earned for r in results)
    if scoring == "all_or_nothing":
        score = 100.0 if passed == len(cases) else 0.0
    else:
        score = round(100.0 * earned / total_points, 2)
    verdict = Verdict.ACCEPTED
    for r in results:  # first non-accepted verdict wins
        if r.verdict is not Verdict.ACCEPTED:
            verdict = r.verdict
            break
    return SubmissionResult(verdict, passed, len(cases), score, results)


def final_score(test_score: float, ai_score: float | None,
                ai_weight: float) -> float:
    """Combine test-case score with AI-judge score (teacher-set weight).

    If the AI judge is unavailable the test score stands alone, so the
    system always produces a verdict (brief section 3)."""
    if ai_score is None:
        return round(test_score, 2)
    w = min(max(ai_weight, 0.0), 1.0)
    return round((1 - w) * test_score + w * ai_score, 2)
