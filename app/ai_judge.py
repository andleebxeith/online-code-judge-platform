"""AI judge: structured assessment of a submission after execution.

The AI judge NEVER receives hidden test-case input or expected output —
only the problem statement, the student's code, and the public verdict
summary. If no AI API key is configured (or the call fails), a local
heuristic produces the same structured JSON, so the system always
produces a verdict (brief section 3). The prompt templates are versioned
in prompts/ (ai_judge_v1.txt, ai_judge_v2.txt).
"""
from __future__ import annotations

import json
import os
import re

REQUIRED_KEYS = {"score", "hard_coded", "suspicious", "feedback"}


def validate_ai_response(data) -> dict:
    """Validate the structured JSON an LLM returns; raise on bad shape."""
    if not isinstance(data, dict):
        raise ValueError("AI response is not an object")
    missing = REQUIRED_KEYS - set(data)
    if missing:
        raise ValueError(f"AI response missing keys: {sorted(missing)}")
    score = float(data["score"])
    if not 0 <= score <= 100:
        raise ValueError("AI score out of range 0..100")
    return {
        "score": round(score, 2),
        "hard_coded": bool(data["hard_coded"]),
        "suspicious": bool(data["suspicious"]),
        "feedback": str(data["feedback"])[:1000],
    }


def _heuristic_assessment(code: str, verdict: str) -> dict:
    """Offline fallback with the same shape as the LLM response."""
    literals = re.findall(
        r"print\(\s*(?:['\"][^'\"]+['\"]|-?\d+(?:\.\d+)?)\s*\)", code)
    branches_on_input = len(re.findall(r"if\s+.*input|==\s*['\"]", code))
    hard_coded = len(literals) >= 1 and "input" not in code \
        and "argv" not in code
    suspicious = hard_coded or branches_on_input >= 4
    lines = [ln for ln in code.splitlines() if ln.strip()]
    score = 70.0
    if verdict == "Accepted":
        score = 85.0
    if hard_coded:
        score = 10.0
    elif suspicious:
        score = 40.0
    if len(lines) <= 2 and not hard_coded:
        score = min(score, 60.0)
    feedback = (
        "Solution looks hard-coded: it prints fixed answers without "
        "reading input." if hard_coded else
        "Solution reads input and computes the answer; structure is "
        "reasonable for this problem." if verdict == "Accepted" else
        "Solution does not pass all cases yet; check edge cases and "
        "input handling.")
    return validate_ai_response({
        "score": score, "hard_coded": hard_coded,
        "suspicious": suspicious, "feedback": feedback})


def assess(code: str, problem_statement: str, verdict: str,
           public_summary: str = "") -> dict:
    """Return the structured AI assessment. Never sees hidden data."""
    api_key = os.environ.get("AI_API_KEY", "").strip()
    if not api_key:
        return _heuristic_assessment(code, verdict)
    # With a key configured, a real deployment would POST the versioned
    # prompt (prompts/ai_judge_v2.txt) + statement + code + public summary
    # to the model and validate_ai_response() the JSON it returns. Any
    # failure falls back to the heuristic so judging never blocks.
    try:
        raise RuntimeError("AI endpoint not wired in this build")
    except Exception:
        return _heuristic_assessment(code, verdict)


def assess_json(code: str, problem_statement: str, verdict: str) -> str:
    return json.dumps(assess(code, problem_statement, verdict))
