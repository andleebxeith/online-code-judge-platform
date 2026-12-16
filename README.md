# Online Code Judge Platform

**Group members**
- Andleeb Shehzadi — SAP 54997
- Meeral Nafees — SAP 59190

AI Driven Software Development — Assignment 2 (Sir Hisham).
Almost-working Online Code Judge: admin / teacher (judge) / student roles,
problems with public + hidden test cases, queued execution in Python, C++
and Java, verdicts, partial & all-or-nothing scoring, an AI judge that
never sees hidden test data, and email via a mail catcher.

## Run from a fresh clone

```bash
cp .env.example .env
docker compose up --build
# in another terminal:
docker compose exec web python -m app.seed
```

- Web app: http://localhost:8000  ·  Health: http://localhost:8000/health
- Mail catcher (Mailpit): http://localhost:8025

Database migrations run automatically on startup (the web app and
worker create/upgrade the SQLite schema in the `judge-data` volume);
there is no separate migrate command. The database is a SQLite file
in that volume, so compose has no separate database service.

## Seeded demo accounts (from .env.example)

| Role    | Email                  | Password (dev only) |
|---------|------------------------|---------------------|
| Admin   | admin@judge.local      | admin12345          |
| Teacher | teacher1@judge.local   | teacher12345        |
| Student | student1@judge.local   | student12345        |

## Tests

```bash
docker compose exec web python tests/test_judge.py
docker compose exec web python tests/test_app.py
# or locally, no Docker needed (stdlib only):
python tests/test_judge.py && python tests/test_app.py
```

## Supported languages

Python 3, C++17 (g++), Java (OpenJDK).

## Status / known limitations (12 Dec 2026)

Done and verified locally (10 tests passing, see `test_output.txt`):
judge core (compare modes, all 8 verdicts, partial & all-or-nothing
scoring, AI-score merge with fallback, hidden-case non-leak); web app
with hashed-password auth, separate admin login, email verification +
password reset via Mailpit; server-side admin/teacher/student roles;
admin user management + queue status; teacher problems with reference
check before publishing, tests with access codes, submissions with
rejudge/override/release; student join, solve view with timer and
autosave, Run on public cases, Submit against all cases with live
status, history; queue worker; idempotent seed (admin, 2 teachers,
10 students, 10 problems × 2 public + 8 hidden, 1 test, samples);
AI judge (structured JSON, hard-code flag, never sees hidden data,
verdict still produced if AI is unavailable) and AI test-case
assistant; /health endpoint.

Still to do before 16 Dec night (see BUILD_PLAN.md): verify
`docker compose up` from a fresh clone (Docker not available on the
build machine yet), per-run sandbox containers (current runner uses a
fresh temp dir + time/output/memory/process limits inside the
no-network worker container — stated honestly, not claimed as full
sandboxing), public GitHub repo with both members' commits/PRs,
the `docker compose up`/`ps` screenshot (19 app screenshots are in
`screenshots/`, see `screenshots/INDEX.md`), and finalising the AI
usage report once the partner details are filled in.
Contribution: testing and documentation Meeral Nafees
