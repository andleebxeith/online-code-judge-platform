"""Web app for the Online Code Judge Platform (stdlib http.server).

Server-side role checks on every page: a student cannot reach teacher
or admin pages, and hidden test-case data is never sent to a student
(only public cases are rendered; submission detail comes from
SubmissionResult.student_view()).
"""
from __future__ import annotations

import html
import json
import os
import secrets
import shutil
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import ai_judge
from .auth import check_password, hash_password, make_session, read_session
from .db import connect, migrate
from .judge import TestCase, judge_submission
from .mailer import send_email

CSS = ("body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem "
       "auto;padding:0 1rem}table{border-collapse:collapse;width:100%}"
       "td,th{border:1px solid #ccc;padding:.4rem;text-align:left}"
       "textarea{width:100%}input,select{margin:.2rem 0}.flag{color:#b00;"
       "font-weight:bold}pre{background:#f4f4f4;padding:.6rem;overflow:auto}")


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def page(title: str, body: str, user=None) -> bytes:
    nav = ""
    if user:
        nav = (f"<p>{esc(user['name'])} ({esc(user['role'])}) · "
               f"<a href='/dashboard'>Dashboard</a> · "
               f"<a href='/logout'>Logout</a></p>")
    return (f"<!doctype html><title>{esc(title)}</title>"
            f"<style>{CSS}</style><h1>{esc(title)}</h1>{nav}{body}"
            ).encode()


class Handler(BaseHTTPRequestHandler):
    conn: sqlite3.Connection  # set per-request in _handle

    # -- plumbing ------------------------------------------------------
    def log_message(self, *args):  # keep test output clean
        pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method):
        self.conn = connect()
        migrate(self.conn)
        parsed = urlparse(self.path)
        self.path_only = parsed.path
        self.query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode() if length else ""
        # Repeated fields (checkboxes) are joined with commas.
        self.form = {k: ",".join(v) for k, v in parse_qs(raw).items()}
        try:
            self.route(method)
        except Exception as exc:  # never leak internals/hidden data
            self.send(500, page("Error", f"<p>Internal error.</p>"))
            print(f"error on {method} {self.path_only}: {exc}")
        finally:
            self.conn.close()

    def send(self, status, body: bytes, ctype="text/html; charset=utf-8",
             extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, to, extra_headers=None):
        self.send(303, b"", extra_headers={"Location": to,
                                           **(extra_headers or {})})

    def current_user(self):
        cookies = dict(
            part.strip().split("=", 1)
            for part in (self.headers.get("Cookie") or "").split(";")
            if "=" in part)
        uid = read_session(cookies.get("session"))
        if uid is None:
            return None
        user = self.conn.execute(
            "SELECT * FROM users WHERE id=? AND is_active=1",
            (uid,)).fetchone()
        return user

    def require(self, *roles):
        user = self.current_user()
        if user is None:
            self.redirect("/login")
            return None
        if roles and user["role"] not in roles:
            self.send(403, page("Forbidden",
                                "<p>You do not have access to this page.</p>",
                                user))
            return None
        return user

    # -- routing -------------------------------------------------------
    def route(self, method):
        p = self.path_only
        routes = {
            ("GET", "/"): self.home,
            ("GET", "/health"): self.health,
            ("GET", "/login"): lambda: self.login_page(),
            ("POST", "/login"): lambda: self.login(),
            ("GET", "/admin/login"): lambda: self.login_page(admin=True),
            ("POST", "/admin/login"): lambda: self.login(admin=True),
            ("GET", "/logout"): self.logout,
            ("GET", "/register"): self.register_page,
            ("POST", "/register"): self.register,
            ("GET", "/verify"): self.verify,
            ("GET", "/forgot"): self.forgot_page,
            ("POST", "/forgot"): self.forgot,
            ("GET", "/reset"): self.reset_page,
            ("POST", "/reset"): self.reset,
            ("GET", "/dashboard"): self.dashboard,
        }
        handler = routes.get((method, p))
        if handler:
            return handler()
        if p.startswith("/admin/"):
            return self.admin_routes(method, p)
        if p.startswith("/teacher/"):
            return self.teacher_routes(method, p)
        if p.startswith("/student/"):
            return self.student_routes(method, p)
        self.send(404, page("Not found", "<p>Page not found.</p>"))

    # -- public --------------------------------------------------------
    def home(self):
        self.send(200, page(
            "Online Code Judge",
            "<p><a href='/login'>Login</a> · <a href='/register'>Register</a>"
            " · <a href='/admin/login'>Admin login</a></p>"))

    def health(self):
        queue = {r["status"]: r["c"] for r in self.conn.execute(
            "SELECT status, COUNT(*) c FROM submissions GROUP BY status")}
        runners = {"python": bool(shutil.which("python3")),
                   "cpp": bool(shutil.which("g++")),
                   "java": bool(shutil.which("javac"))}
        body = json.dumps({"database": "ok", "queue": queue,
                           "runner": runners}).encode()
        self.send(200, body, "application/json")

    def login_page(self, admin=False, error=""):
        action = "/admin/login" if admin else "/login"
        title = "Admin Login" if admin else "Login"
        self.send(200, page(title, f"""
            <p>{esc(error)}</p>
            <form method="post" action="{action}">
            <label>Email <input name="email" required></label><br>
            <label>Password <input name="password" type="password"
              required></label><br>
            <button>Login</button></form>
            <p><a href="/forgot">Forgot password?</a> ·
            <a href="/register">Register</a></p>"""))

    def login(self, admin=False):
        user = self.conn.execute(
            "SELECT * FROM users WHERE email=?",
            (self.form.get("email", ""),)).fetchone()
        ok = (user and user["is_active"]
              and check_password(self.form.get("password", ""),
                                 user["password_hash"]))
        if ok and admin and user["role"] != "admin":
            ok = False
        if not ok:
            return self.login_page(admin, "Invalid email or password.")
        if not user["is_verified"]:
            return self.login_page(
                admin, "Please verify your email first (check Mailpit).")
        cookie = f"session={make_session(user['id'])}; Path=/; HttpOnly"
        self.redirect("/dashboard", {"Set-Cookie": cookie})

    def logout(self):
        self.redirect("/", {"Set-Cookie": "session=; Path=/; Max-Age=0"})

    def register_page(self, error=""):
        self.send(200, page("Register", f"""
            <p>{esc(error)}</p>
            <form method="post" action="/register">
            <label>Name <input name="name" required></label><br>
            <label>Email <input name="email" required></label><br>
            <label>Password <input name="password" type="password"
              required></label><br>
            <button>Register as student</button></form>"""))

    def _token_email(self, user_id, email, kind):
        token = secrets.token_urlsafe(24)
        self.conn.execute(
            "INSERT INTO tokens (user_id,kind,token) VALUES (?,?,?)",
            (user_id, kind, token))
        self.conn.commit()
        link = (f"http://localhost:8000/{'verify' if kind=='verify' else 'reset'}"
                f"?token={token}")
        subject = ("Verify your Online Code Judge account"
                   if kind == "verify" else "Reset your password")
        send_email(self.conn, email, subject,
                   f"Welcome to the Online Code Judge.\nOpen this link: {link}\n")

    def register(self):
        email = self.form.get("email", "").strip()
        if self.conn.execute("SELECT 1 FROM users WHERE email=?",
                             (email,)).fetchone():
            return self.register_page("That email is already registered.")
        cur = self.conn.execute(
            "INSERT INTO users (email,name,password_hash,role)"
            " VALUES (?,?,?,'student')",
            (email, self.form.get("name", ""),
             hash_password(self.form.get("password", ""))))
        self.conn.commit()
        self._token_email(cur.lastrowid, email, "verify")
        self.send(200, page("Registered",
                            "<p>Check the mail catcher (Mailpit, port 8025) "
                            "for the verification link.</p>"))

    def verify(self):
        row = self.conn.execute(
            "SELECT * FROM tokens WHERE token=? AND kind='verify' AND used=0",
            (self.query.get("token", ""),)).fetchone()
        if not row:
            return self.send(400, page("Verify", "<p>Invalid link.</p>"))
        self.conn.execute("UPDATE users SET is_verified=1 WHERE id=?",
                          (row["user_id"],))
        self.conn.execute("UPDATE tokens SET used=1 WHERE id=?", (row["id"],))
        self.conn.commit()
        self.send(200, page("Verified",
                            "<p>Email verified. <a href='/login'>Login</a></p>"))

    def forgot_page(self):
        self.send(200, page("Forgot password", """
            <form method="post" action="/forgot">
            <label>Email <input name="email" required></label>
            <button>Send reset link</button></form>"""))

    def forgot(self):
        user = self.conn.execute(
            "SELECT * FROM users WHERE email=?",
            (self.form.get("email", ""),)).fetchone()
        if user:
            self._token_email(user["id"], user["email"], "reset")
        self.send(200, page("Forgot password",
                            "<p>If that email exists, a reset link was sent "
                            "to the mail catcher.</p>"))

    def reset_page(self, error=""):
        self.send(200, page("Reset password", f"""
            <p>{esc(error)}</p>
            <form method="post" action="/reset">
            <input type="hidden" name="token"
              value="{esc(self.query.get('token',''))}">
            <label>New password <input name="password" type="password"
              required></label><button>Reset</button></form>"""))

    def reset(self):
        row = self.conn.execute(
            "SELECT * FROM tokens WHERE token=? AND kind='reset' AND used=0",
            (self.form.get("token", ""),)).fetchone()
        if not row:
            return self.reset_page("Invalid or used link.")
        self.conn.execute(
            "UPDATE users SET password_hash=? WHERE id=?",
            (hash_password(self.form.get("password", "")), row["user_id"]))
        self.conn.execute("UPDATE tokens SET used=1 WHERE id=?", (row["id"],))
        self.conn.commit()
        self.send(200, page("Reset", "<p>Password reset. "
                                     "<a href='/login'>Login</a></p>"))

    def dashboard(self):
        user = self.require()
        if not user:
            return
        links = {
            "admin": "<a href='/admin/users'>Manage users</a> · "
                     "<a href='/admin/queue'>Queue status</a>",
            "teacher": "<a href='/teacher/problems'>Problems</a> · "
                       "<a href='/teacher/tests'>Tests</a> · "
                       "<a href='/teacher/submissions'>Submissions</a>",
            "student": "<a href='/student/join'>Join a test</a> · "
                       "<a href='/student/problems'>Problems</a> · "
                       "<a href='/student/history'>My submissions</a>",
        }[user["role"]]
        self.send(200, page("Dashboard", f"<p>{links}</p>", user))

    # -- admin ---------------------------------------------------------
    def admin_routes(self, method, p):
        user = self.require("admin")
        if not user:
            return
        if p == "/admin/queue" and method == "GET":
            rows = self.conn.execute(
                "SELECT status, COUNT(*) c FROM submissions"
                " GROUP BY status").fetchall()
            body = "<table><tr><th>Status</th><th>Count</th></tr>" + "".join(
                f"<tr><td>{esc(r['status'])}</td><td>{r['c']}</td></tr>"
                for r in rows) + "</table>"
            return self.send(200, page("Submission Queue", body, user))
        if p == "/admin/users" and method == "GET":
            rows = self.conn.execute(
                "SELECT * FROM users WHERE role!='admin' ORDER BY role,email"
            ).fetchall()
            body = """
            <h2>Create account</h2>
            <form method="post" action="/admin/users/create">
            <input name="name" placeholder="Name" required>
            <input name="email" placeholder="Email" required>
            <input name="password" placeholder="Password" required>
            <select name="role"><option>teacher</option>
            <option>student</option></select>
            <button>Create</button></form>
            <h2>Accounts</h2><table>
            <tr><th>Name</th><th>Email</th><th>Role</th><th>Active</th>
            <th>Actions</th></tr>"""
            for r in rows:
                body += f"""<tr><td>{esc(r['name'])}</td><td>{esc(r['email'])}
                </td><td>{esc(r['role'])}</td><td>{r['is_active']}</td><td>
                <form method="post" action="/admin/users/{r['id']}/toggle">
                <button>{'Deactivate' if r['is_active'] else 'Activate'}
                </button></form>
                <form method="post" action="/admin/users/{r['id']}/delete">
                <button>Delete</button></form></td></tr>"""
            return self.send(200, page("Manage Users", body + "</table>", user))
        if p == "/admin/users/create" and method == "POST":
            role = self.form.get("role")
            if role not in ("teacher", "student"):
                return self.send(400, page("Error", "<p>Bad role.</p>", user))
            self.conn.execute(
                "INSERT INTO users (email,name,password_hash,role,is_verified)"
                " VALUES (?,?,?,?,1)",
                (self.form["email"], self.form["name"],
                 hash_password(self.form["password"]), role))
            self.conn.commit()
            send_email(self.conn, self.form["email"],
                       "Your Online Code Judge account",
                       f"Welcome {self.form['name']}, your {role} account "
                       "is ready. Login at http://localhost:8000/login")
            return self.redirect("/admin/users")
        parts = p.split("/")  # /admin/users/<id>/<action>
        if len(parts) == 5 and parts[2] == "users" and method == "POST":
            uid, action = int(parts[3]), parts[4]
            if action == "toggle":
                self.conn.execute(
                    "UPDATE users SET is_active=1-is_active WHERE id=?",
                    (uid,))
            elif action == "delete":
                self.conn.execute("DELETE FROM users WHERE id=?", (uid,))
            self.conn.commit()
            return self.redirect("/admin/users")
        self.send(404, page("Not found", "<p>Page not found.</p>", user))

    # -- teacher -------------------------------------------------------
    def teacher_routes(self, method, p):
        user = self.require("teacher")
        if not user:
            return
        if p == "/teacher/problems" and method == "GET":
            rows = self.conn.execute(
                "SELECT * FROM problems ORDER BY id").fetchall()
            body = "<table><tr><th>Title</th><th>Published</th>" \
                   "<th>Reference OK</th><th></th></tr>"
            for r in rows:
                body += (f"<tr><td>{esc(r['title'])}</td>"
                         f"<td>{r['published']}</td>"
                         f"<td>{r['reference_ok']}</td>"
                         f"<td><a href='/teacher/problems/{r['id']}/assistant'>"
                         "AI test-case assistant</a></td></tr>")
            body += """</table><h2>New problem</h2>
            <form method="post" action="/teacher/problems/create">
            <input name="title" placeholder="Title" required><br>
            <textarea name="statement" rows="4" placeholder="Statement"
              required></textarea>
            <textarea name="starter_code" rows="3"
              placeholder="Starter code"></textarea>
            <textarea name="reference_solution" rows="4"
              placeholder="Reference solution (Python)" required></textarea>
            <textarea name="public_cases" rows="3"
              placeholder='Public cases JSON: [["stdin","expected"],...]'
              required></textarea>
            <textarea name="hidden_cases" rows="3"
              placeholder='Hidden cases JSON: [["stdin","expected"],...]'
              required></textarea>
            <label>Scoring <select name="scoring"><option>partial</option>
            <option>all_or_nothing</option></select></label>
            <label>AI weight <input name="ai_weight" value="0.2"></label>
            <button>Create, check reference, publish</button></form>"""
            return self.send(200, page("Problems", body, user))
        if p == "/teacher/problems/create" and method == "POST":
            return self._create_problem(user)
        if p == "/teacher/tests" and method == "GET":
            problems = self.conn.execute(
                "SELECT * FROM problems WHERE published=1").fetchall()
            tests = self.conn.execute("SELECT * FROM tests").fetchall()
            body = "<table><tr><th>Title</th><th>Access code</th>" \
                   "<th>Released</th><th></th></tr>"
            for t in tests:
                body += (f"<tr><td>{esc(t['title'])}</td>"
                         f"<td>{esc(t['access_code'])}</td>"
                         f"<td>{t['results_released']}</td><td>"
                         f"<form method='post' action='/teacher/tests/"
                         f"{t['id']}/release'><button>Release results"
                         "</button></form></td></tr>")
            body += """</table><h2>New test</h2>
            <form method="post" action="/teacher/tests/create">
            <input name="title" placeholder="Title" required>
            <input name="access_code" placeholder="Access code" required>
            <label>Starts <input name="starts_at" type="datetime-local">
            </label>
            <label>Ends <input name="ends_at" type="datetime-local"></label>
            <label>Duration (minutes)
            <input name="duration_minutes" value="60"></label><br>"""
            for prob in problems:
                body += (f"<label><input type='checkbox' name='problem_ids'"
                         f" value='{prob['id']}'> {esc(prob['title'])}"
                         "</label><br>")
            body += "<button>Create test</button></form>"
            return self.send(200, page("Tests", body, user))
        if p == "/teacher/tests/create" and method == "POST":
            cur = self.conn.execute(
                "INSERT INTO tests (teacher_id,title,access_code,starts_at,"
                "ends_at,duration_minutes) VALUES (?,?,?,?,?,?)",
                (user["id"], self.form["title"], self.form["access_code"],
                 self.form.get("starts_at", ""), self.form.get("ends_at", ""),
                 int(self.form.get("duration_minutes") or 60)))
            # parse_qs collapses repeats in self.form; re-read raw ids
            for pid in self.form.get("problem_ids", "").split(","):
                if pid.strip().isdigit():
                    self.conn.execute(
                        "INSERT OR IGNORE INTO test_problems VALUES (?,?)",
                        (cur.lastrowid, int(pid)))
            self.conn.commit()
            return self.redirect("/teacher/tests")
        if p.startswith("/teacher/tests/") and p.endswith("/release") \
                and method == "POST":
            test_id = int(p.split("/")[3])
            self.conn.execute(
                "UPDATE tests SET results_released=1 WHERE id=?", (test_id,))
            self.conn.commit()
            students = self.conn.execute(
                "SELECT u.email FROM enrollments e JOIN users u"
                " ON u.id=e.student_id WHERE e.test_id=?",
                (test_id,)).fetchall()
            for s in students:
                send_email(self.conn, s["email"], "Results released",
                           "Your test results are now available in the "
                           "Online Code Judge.")
            return self.redirect("/teacher/tests")
        if p == "/teacher/submissions" and method == "GET":
            rows = self.conn.execute(
                "SELECT s.*, u.name student, pr.title problem"
                " FROM submissions s JOIN users u ON u.id=s.student_id"
                " JOIN problems pr ON pr.id=s.problem_id"
                " ORDER BY s.id DESC").fetchall()
            body = ("<table><tr><th>Student</th><th>Problem</th><th>Status</th>"
                    "<th>Verdict</th><th>Passed</th><th>Final</th>"
                    "<th>AI assessment</th><th>Actions</th></tr>")
            for r in rows:
                flag = " <span class='flag'>FLAGGED</span>" if r["flagged"] \
                    else ""
                body += f"""<tr><td>{esc(r['student'])}</td>
                <td>{esc(r['problem'])}</td><td>{esc(r['status'])}</td>
                <td>{esc(r['verdict'])}{flag}</td>
                <td>{esc(r['passed'])}/{esc(r['total'])}</td>
                <td>{esc(r['final_score'])}</td>
                <td><pre>{esc(r['ai_assessment'])}</pre>
                <details><summary>code</summary>
                <pre>{esc(r['code'])}</pre></details></td>
                <td><form method="post"
                  action="/teacher/submissions/{r['id']}/rejudge">
                  <button>Rejudge</button></form>
                <form method="post"
                  action="/teacher/submissions/{r['id']}/override">
                  <input name="score" size="5" placeholder="score">
                  <button>Override</button></form></td></tr>"""
            return self.send(200, page("Submissions", body + "</table>", user))
        if p.startswith("/teacher/submissions/") and method == "POST":
            sid = int(p.split("/")[3])
            if p.endswith("/rejudge"):
                self.conn.execute(
                    "UPDATE submissions SET status='queued', verdict=NULL"
                    " WHERE id=?", (sid,))
            elif p.endswith("/override"):
                self.conn.execute(
                    "UPDATE submissions SET final_score=? WHERE id=?",
                    (float(self.form["score"]), sid))
            self.conn.commit()
            return self.redirect("/teacher/submissions")
        if "/assistant" in p:
            return self._assistant(user, method, p)
        self.send(404, page("Not found", "<p>Page not found.</p>", user))

    def _create_problem(self, user):
        try:
            public = json.loads(self.form["public_cases"])
            hidden = json.loads(self.form["hidden_cases"])
        except (ValueError, KeyError):
            return self.send(400, page("Error",
                                       "<p>Cases must be JSON pairs.</p>",
                                       user))
        cases = [TestCase(s, e, True) for s, e in public] + \
                [TestCase(s, e, False) for s, e in hidden]
        # Reference-solution check before publishing (brief section 3).
        check = judge_submission(
            "python", self.form["reference_solution"], cases)
        reference_ok = check.verdict.value == "Accepted"
        cur = self.conn.execute(
            "INSERT INTO problems (teacher_id,title,statement,starter_code,"
            "reference_solution,scoring,ai_weight,published,reference_ok)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (user["id"], self.form["title"], self.form["statement"],
             self.form.get("starter_code", ""),
             self.form["reference_solution"],
             self.form.get("scoring", "partial"),
             float(self.form.get("ai_weight") or 0.2),
             1 if reference_ok else 0, 1 if reference_ok else 0))
        for case in cases:
            self.conn.execute(
                "INSERT INTO test_cases (problem_id,stdin,expected,is_public)"
                " VALUES (?,?,?,?)",
                (cur.lastrowid, case.stdin, case.expected,
                 1 if case.is_public else 0))
        self.conn.commit()
        msg = ("Reference solution passed all cases — problem published."
               if reference_ok else
               "Reference solution did NOT pass all cases — problem saved "
               "unpublished. Fix the reference or the cases.")
        self.send(200, page("Problem", f"<p>{msg}</p>"
                            "<a href='/teacher/problems'>Back</a>", user))

    def _assistant(self, user, method, p):
        """AI test-case assistant: teacher gives inputs, expected outputs
        come from running the reference solution, teacher approves."""
        pid = int(p.split("/")[3])
        problem = self.conn.execute(
            "SELECT * FROM problems WHERE id=?", (pid,)).fetchone()
        if not problem:
            return self.send(404, page("Not found", "<p>No problem.</p>", user))
        if method == "GET":
            body = f"""<p>Problem: {esc(problem['title'])}</p>
            <form method="post" action="/teacher/problems/{pid}/assistant">
            <textarea name="inputs" rows="5"
              placeholder="One test input per line"></textarea>
            <button>Propose test cases</button></form>"""
            return self.send(200, page("AI Test-Case Assistant", body, user))
        if p.endswith("/assistant/approve"):
            for stdin, expected in json.loads(self.form["proposed"]):
                self.conn.execute(
                    "INSERT INTO test_cases (problem_id,stdin,expected,"
                    "is_public) VALUES (?,?,?,0)", (pid, stdin, expected))
            self.conn.commit()
            return self.redirect("/teacher/problems")
        proposed = []
        for line in self.form.get("inputs", "").splitlines():
            if not line.strip():
                continue
            stdin = line + "\n"
            # Expected output from the reference solution, never invented.
            probe = judge_submission(
                "python", problem["reference_solution"],
                [TestCase(stdin, "", True)])
            stdout = probe.cases[0].stdout or ""
            proposed.append([stdin, stdout.strip()])
        rows = "".join(
            f"<tr><td><pre>{esc(s)}</pre></td><td><pre>{esc(e)}</pre></td></tr>"
            for s, e in proposed)
        body = f"""<table><tr><th>Input</th><th>Expected (from reference)
        </th></tr>{rows}</table>
        <form method="post"
          action="/teacher/problems/{pid}/assistant/approve">
        <input type="hidden" name="proposed"
          value="{esc(json.dumps(proposed))}">
        <button>Approve and add as hidden cases</button></form>"""
        self.send(200, page("Proposed Test Cases", body, user))

    # -- student -------------------------------------------------------
    def student_routes(self, method, p):
        user = self.require("student")
        if not user:
            return
        if p == "/student/join":
            if method == "GET":
                return self.send(200, page("Join a Test", """
                    <form method="post" action="/student/join">
                    <input name="access_code" placeholder="Access code"
                      required><button>Join</button></form>""", user))
            test = self.conn.execute(
                "SELECT * FROM tests WHERE access_code=?",
                (self.form.get("access_code", ""),)).fetchone()
            if not test:
                return self.send(404, page("Join a Test",
                                           "<p>Invalid access code.</p>",
                                           user))
            self.conn.execute(
                "INSERT OR IGNORE INTO enrollments (test_id,student_id)"
                " VALUES (?,?)",
                (test["id"], user["id"]))
            self.conn.commit()
            return self.redirect("/student/problems")
        if p == "/student/problems" and method == "GET":
            rows = self.conn.execute(
                "SELECT * FROM problems WHERE published=1 ORDER BY id"
            ).fetchall()
            body = "".join(
                f"<p><a href='/student/solve/{r['id']}'>{esc(r['title'])}"
                "</a></p>" for r in rows)
            return self.send(200, page("Problems", body, user))
        if p == "/student/history" and method == "GET":
            rows = self.conn.execute(
                "SELECT s.*, pr.title problem, t.results_released"
                " FROM submissions s JOIN problems pr ON pr.id=s.problem_id"
                " LEFT JOIN tests t ON t.id=s.test_id"
                " WHERE s.student_id=? ORDER BY s.id DESC",
                (user["id"],)).fetchall()
            body = ("<table><tr><th>Problem</th><th>Status</th><th>Verdict</th>"
                    "<th>Passed</th><th>Score</th></tr>")
            for r in rows:
                released = r["results_released"] or r["test_id"] is None
                score = esc(r["final_score"]) if released else "not released"
                body += (f"<tr><td>{esc(r['problem'])}</td>"
                         f"<td>{esc(r['status'])}</td>"
                         f"<td>{esc(r['verdict'])}</td>"
                         f"<td>{esc(r['passed'])}/{esc(r['total'])}</td>"
                         f"<td>{score}</td></tr>")
            return self.send(200, page("My Submissions",
                                       body + "</table>", user))
        if p.startswith("/student/solve/"):
            return self._solve(user, method, p)
        if p.startswith("/student/submission/") and method == "GET":
            sid = int(p.split("/")[3])
            r = self.conn.execute(
                "SELECT * FROM submissions WHERE id=? AND student_id=?",
                (sid, user["id"])).fetchone()
            if not r:
                return self.send(404, page("Not found",
                                           "<p>No submission.</p>", user))
            # Student view: verdict + counts + public detail only.
            body = json.dumps({
                "status": r["status"], "verdict": r["verdict"],
                "passed": r["passed"], "total": r["total"],
                "public_cases": json.loads(r["public_detail"] or "[]"),
            }).encode()
            return self.send(200, body, "application/json")
        self.send(404, page("Not found", "<p>Page not found.</p>", user))

    def _solve(self, user, method, p):
        parts = p.split("/")  # /student/solve/<id>[/run|/submit|/autosave]
        pid = int(parts[3])
        action = parts[4] if len(parts) > 4 else ""
        problem = self.conn.execute(
            "SELECT * FROM problems WHERE id=? AND published=1",
            (pid,)).fetchone()
        if not problem:
            return self.send(404, page("Not found", "<p>No problem.</p>", user))
        if method == "GET":
            public = self.conn.execute(
                "SELECT stdin, expected FROM test_cases"
                " WHERE problem_id=? AND is_public=1 ORDER BY id",
                (pid,)).fetchall()
            saved = self.conn.execute(
                "SELECT * FROM autosaves WHERE student_id=? AND problem_id=?",
                (user["id"], pid)).fetchone()
            code = saved["code"] if saved else problem["starter_code"]
            examples = "".join(
                f"<p>Input:<pre>{esc(c['stdin'])}</pre>"
                f"Output:<pre>{esc(c['expected'])}</pre></p>" for c in public)
            body = f"""
            <div style="display:flex;gap:1rem">
            <div style="flex:1"><p>{esc(problem['statement'])}</p>
            <h3>Examples</h3>{examples}</div>
            <div style="flex:1">
            <p>Time left: <span id="timer">--:--</span></p>
            <form id="solve" method="post">
            <select name="language" id="language">
            <option value="python">Python</option>
            <option value="cpp">C++</option>
            <option value="java">Java</option></select>
            <textarea name="code" id="code" rows="18">{esc(code)}</textarea>
            <button formaction="/student/solve/{pid}/run">Run (public
              cases)</button>
            <button formaction="/student/solve/{pid}/submit">Submit (all
              cases)</button></form>
            <pre id="status"></pre></div></div>
            <script>
            let left = 60 * 60;
            setInterval(() => {{ left = Math.max(0, left - 1);
              document.getElementById('timer').textContent =
                String(Math.floor(left/60)).padStart(2,'0') + ':' +
                String(left%60).padStart(2,'0'); }}, 1000);
            // Autosave every 10 seconds.
            setInterval(() => {{
              const data = new URLSearchParams({{
                language: document.getElementById('language').value,
                code: document.getElementById('code').value}});
              fetch('/student/solve/{pid}/autosave',
                    {{method:'POST', body:data}});
            }}, 10000);
            </script>"""
            return self.send(200, page(problem["title"], body, user))
        language = self.form.get("language", "python")
        code = self.form.get("code", "")
        if action == "autosave":
            self.conn.execute(
                "INSERT INTO autosaves (student_id,problem_id,language,code)"
                " VALUES (?,?,?,?) ON CONFLICT(student_id,problem_id)"
                " DO UPDATE SET language=excluded.language,"
                " code=excluded.code, updated_at=datetime('now')",
                (user["id"], pid, language, code))
            self.conn.commit()
            return self.send(200, b'{"saved": true}', "application/json")
        if action == "run":
            rows = self.conn.execute(
                "SELECT * FROM test_cases WHERE problem_id=? AND is_public=1",
                (pid,)).fetchall()
            cases = [TestCase(r["stdin"], r["expected"], True)
                     for r in rows]
            result = judge_submission(
                language, code, cases,
                compare_mode=problem["compare_mode"])
            detail = "".join(
                f"<p>{esc(c['verdict'])} — output:"
                f"<pre>{esc(c['stdout'])}</pre>"
                f"<pre>{esc(c['stderr'])}</pre></p>"
                for c in result.student_view()["public_cases"])
            return self.send(200, page(
                "Run Results",
                f"<p>{result.passed}/{result.total} public cases passed."
                f"</p>{detail}<a href='/student/solve/{pid}'>Back</a>",
                user))
        if action == "submit":
            test = self.conn.execute(
                "SELECT t.id FROM tests t JOIN test_problems tp"
                " ON tp.test_id=t.id JOIN enrollments e ON e.test_id=t.id"
                " WHERE tp.problem_id=? AND e.student_id=? LIMIT 1",
                (pid, user["id"])).fetchone()
            cur = self.conn.execute(
                "INSERT INTO submissions (student_id,problem_id,test_id,"
                "language,code) VALUES (?,?,?,?,?)",
                (user["id"], pid, test["id"] if test else None,
                 language, code))
            self.conn.commit()
            sid = cur.lastrowid
            body = f"""<p>Submission queued. Live status:
            <span id="st">queued</span></p>
            <script>
            const poll = setInterval(async () => {{
              const r = await fetch('/student/submission/{sid}');
              const d = await r.json();
              document.getElementById('st').textContent =
                d.status + (d.verdict ? ' — ' + d.verdict + ' (' +
                  d.passed + '/' + d.total + ' passed)' : '');
              if (d.status === 'done') clearInterval(poll);
            }}, 1000);
            </script>
            <p><a href="/student/history">My submissions</a></p>"""
            return self.send(200, page("Submitted", body, user))
        self.send(404, page("Not found", "<p>Page not found.</p>", user))


def make_server(port: int = 8000) -> ThreadingHTTPServer:
    conn = connect()
    migrate(conn)
    conn.close()
    return ThreadingHTTPServer(("0.0.0.0", port), Handler)


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    print(f"web: listening on :{port}", flush=True)
    make_server(port).serve_forever()


if __name__ == "__main__":
    main()
