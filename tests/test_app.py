"""App tests: seed, permissions, hidden-leak, e2e journey, AI validation,
execution verdicts in Python + C++, malicious code.
Run: python tests/test_app.py   (or pytest)
Uses a temp database; no Docker needed.
"""
import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.cookiejar import CookieJar

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["SECRET_KEY"] = "test-secret"

from app import ai_judge  # noqa: E402
from app.db import connect, migrate  # noqa: E402
from app.judge import TestCase, Verdict, run_one  # noqa: E402
from app.main import make_server  # noqa: E402
from app.seed import seed  # noqa: E402
from app.worker import process_queue  # noqa: E402

BASE = None


def _client():
    jar = CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))


def _req(opener, path, data=None):
    url = BASE + path
    if data is not None:
        data = urllib.parse.urlencode(data).encode()
    try:
        with opener.open(url, data=data, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def _login(email, password):
    opener = _client()
    status, _ = _req(opener, "/login",
                     {"email": email, "password": password})
    assert status == 200, (email, status)
    return opener


def test_seed_idempotent_and_complete():
    conn = connect()
    seed(conn)
    seed(conn)  # second run must not duplicate
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    assert q("SELECT COUNT(*) FROM users WHERE role='admin'") == 1
    assert q("SELECT COUNT(*) FROM users WHERE role='teacher'") == 2
    assert q("SELECT COUNT(*) FROM users WHERE role='student'") == 10
    assert q("SELECT COUNT(*) FROM problems") == 10
    for (pid,) in conn.execute("SELECT id FROM problems"):
        pub = q(f"SELECT COUNT(*) FROM test_cases WHERE problem_id={pid}"
                " AND is_public=1")
        hid = q(f"SELECT COUNT(*) FROM test_cases WHERE problem_id={pid}"
                " AND is_public=0")
        assert (pub, hid) == (2, 8), (pid, pub, hid)
    assert q("SELECT COUNT(*) FROM tests") == 1
    assert q("SELECT COUNT(*) FROM submissions") >= 3
    conn.close()


def test_permissions_and_hidden_leak():
    student = _login("student1@judge.local", "student12345")
    for path in ("/admin/users", "/teacher/problems",
                 "/teacher/submissions"):
        status, _ = _req(student, path)
        assert status == 403, (path, status)
    # Solve page shows public examples only, never hidden data.
    status, body = _req(student, "/student/solve/1")
    assert status == 200
    assert "100 200" not in body and "123456" not in body
    # Another student's submission is not visible.
    status, _ = _req(student, "/student/submission/2")
    assert status == 404


def test_e2e_journey():
    admin = _client()
    status, _ = _req(admin, "/admin/login",
                     {"email": "admin@judge.local",
                      "password": "admin12345"})
    assert status == 200
    _req(admin, "/admin/users/create",
         {"name": "E2E Teacher", "email": "e2e-teacher@judge.local",
          "password": "teacher12345", "role": "teacher"})
    _req(admin, "/admin/users/create",
         {"name": "E2E Student", "email": "e2e-student@judge.local",
          "password": "student12345", "role": "student"})
    teacher = _login("e2e-teacher@judge.local", "teacher12345")
    status, body = _req(teacher, "/teacher/problems/create", {
        "title": "E2E Double", "statement": "Read n, print 2n.",
        "starter_code": "n = int(input())\n",
        "reference_solution": "print(int(input()) * 2)\n",
        "public_cases": json.dumps([["3\n", "6"], ["5\n", "10"]]),
        "hidden_cases": json.dumps([["7\n", "14"], ["100\n", "200"]]),
        "scoring": "partial", "ai_weight": "0.2"})
    assert "published" in body, body
    conn = connect()
    pid = conn.execute(
        "SELECT id FROM problems WHERE title='E2E Double'").fetchone()[0]
    conn.close()
    _req(teacher, "/teacher/tests/create", {
        "title": "E2E Test", "access_code": "E2E2026",
        "duration_minutes": "30", "problem_ids": str(pid)})
    student = _login("e2e-student@judge.local", "student12345")
    _req(student, "/student/join", {"access_code": "E2E2026"})
    status, body = _req(student, f"/student/solve/{pid}/run", {
        "language": "python", "code": "print(int(input()) * 2)\n"})
    assert "2/2 public cases passed" in body, body
    status, body = _req(student, f"/student/solve/{pid}/submit", {
        "language": "python", "code": "print(int(input()) * 2)\n"})
    assert "queued" in body
    conn = connect()
    assert process_queue(conn) >= 1  # worker judges it
    row = conn.execute(
        "SELECT * FROM submissions ORDER BY id DESC LIMIT 1").fetchone()
    assert row["verdict"] == "Accepted" and row["passed"] == 4
    assert "100" not in (row["public_detail"] or "")  # hidden input
    conn.close()
    status, body = _req(student, f"/student/submission/{row['id']}")
    data = json.loads(body)
    assert data["verdict"] == "Accepted" and data["passed"] == 4
    # Teacher releases results; student history then shows the score.
    conn = connect()
    test_id = conn.execute(
        "SELECT id FROM tests WHERE access_code='E2E2026'").fetchone()[0]
    conn.close()
    _req(teacher, f"/teacher/tests/{test_id}/release", {})
    status, body = _req(student, "/student/history")
    assert "100" in body and "not released" not in body


def test_ai_response_validation():
    good = ai_judge.validate_ai_response(
        {"score": 90, "hard_coded": False, "suspicious": False,
         "feedback": "ok"})
    assert good["score"] == 90
    for bad in ({"score": 90}, {"score": 200, "hard_coded": False,
                                "suspicious": False, "feedback": "x"},
                "not a dict"):
        try:
            ai_judge.validate_ai_response(bad)
            raise AssertionError(f"accepted bad AI response {bad}")
        except (ValueError, TypeError):
            pass
    flagged = ai_judge.assess("print('5')\nprint('30')\n", "add", "Accepted")
    assert flagged["hard_coded"] is True


def test_execution_verdicts_two_languages_and_malicious():
    case = TestCase("2 3\n", "5\n", is_public=True)
    cpp_ok = ("#include <bits/stdc++.h>\nusing namespace std;"
              "int main(){int a,b;cin>>a>>b;cout<<a+b;}")
    assert run_one("cpp", cpp_ok, case).verdict is Verdict.ACCEPTED
    assert run_one("cpp", "int main(){syntax error}", case).verdict \
        is Verdict.COMPILATION_ERROR
    assert run_one("python", "while True: pass\n", case,
                   time_limit_s=0.5).verdict is Verdict.TIME_LIMIT
    # Fork bomb attempt is contained by process limits / timeout.
    bomb = "import os\nwhile True:\n    os.fork()\n"
    assert run_one("python", bomb, case, time_limit_s=1.0).verdict in (
        Verdict.TIME_LIMIT, Verdict.RUNTIME_ERROR, Verdict.MEMORY_LIMIT)
    # Huge output and host-file read do not crash the judge.
    assert run_one("python", "print('x'*5000000)\n", case).verdict \
        is Verdict.OUTPUT_LIMIT
    leak = run_one("python",
                   "print(open('/etc/passwd').read())\n", case)
    assert leak.verdict is Verdict.WRONG_ANSWER  # judged, not leaked as pass


def _run_all():
    global BASE
    conn = connect()
    migrate(conn)
    seed(conn)
    conn.close()
    server = make_server(0)
    BASE = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    order = ["test_seed_idempotent_and_complete",
             "test_permissions_and_hidden_leak", "test_e2e_journey",
             "test_ai_response_validation",
             "test_execution_verdicts_two_languages_and_malicious"]
    for name in order:
        globals()[name]()
        print("PASS", name)
    server.shutdown()
    print("All app tests passed.")


if __name__ == "__main__":
    _run_all()
