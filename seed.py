"""Idempotent seed: admin, 2 teachers, 10 students, 10 problems
(each 2 public + 8 hidden cases, starter + reference solution),
1 ready-to-use test, and a few sample submissions.

Run inside the container:  python -m app.seed
Running it twice creates no duplicates (users/problems/test are
matched by email/title/access code before inserting).
"""
from __future__ import annotations

import os
import sqlite3

from .auth import hash_password
from .db import connect, migrate
from .worker import judge_one

# (title, statement, starter, reference, [(stdin, expected), ...] x10)
# First 2 cases are public, the other 8 hidden.
PROBLEMS = [
    ("Add Two Numbers", "Read two integers and print their sum.",
     "a, b = map(int, input().split())\n# print the sum\n",
     "a, b = map(int, input().split())\nprint(a + b)\n",
     [("2 3\n", "5"), ("10 20\n", "30"), ("0 0\n", "0"),
      ("-5 5\n", "0"), ("100 200\n", "300"), ("7 -3\n", "4"),
      ("999 1\n", "1000"), ("-10 -20\n", "-30"), ("42 58\n", "100"),
      ("123456 654321\n", "777777")]),
    ("Square of a Number", "Read one integer and print its square.",
     "n = int(input())\n# print n squared\n",
     "n = int(input())\nprint(n * n)\n",
     [("3\n", "9"), ("5\n", "25"), ("0\n", "0"), ("-4\n", "16"),
      ("10\n", "100"), ("12\n", "144"), ("-1\n", "1"), ("25\n", "625"),
      ("100\n", "10000"), ("7\n", "49")]),
    ("Even or Odd", "Read one integer; print Even if it is even, else Odd.",
     "n = int(input())\n",
     "n = int(input())\nprint('Even' if n % 2 == 0 else 'Odd')\n",
     [("4\n", "Even"), ("7\n", "Odd"), ("0\n", "Even"), ("-3\n", "Odd"),
      ("100\n", "Even"), ("99\n", "Odd"), ("2\n", "Even"), ("1\n", "Odd"),
      ("-8\n", "Even"), ("12345\n", "Odd")]),
    ("Maximum of Three", "Read three integers and print the largest.",
     "a, b, c = map(int, input().split())\n",
     "print(max(map(int, input().split())))\n",
     [("1 2 3\n", "3"), ("9 5 2\n", "9"), ("4 4 4\n", "4"),
      ("-1 -2 -3\n", "-1"), ("10 20 15\n", "20"), ("0 0 1\n", "1"),
      ("100 99 98\n", "100"), ("5 5 6\n", "6"), ("-10 0 10\n", "10"),
      ("7 7 7\n", "7")]),
    ("Sum of a List",
     "First line n, second line n integers. Print their sum.",
     "n = int(input())\nnums = list(map(int, input().split()))\n",
     "n = int(input())\nprint(sum(map(int, input().split())))\n",
     [("3\n1 2 3\n", "6"), ("5\n10 20 30 40 50\n", "150"),
      ("1\n42\n", "42"), ("4\n-1 -2 -3 -4\n", "-10"),
      ("2\n100 200\n", "300"), ("6\n1 1 1 1 1 1\n", "6"),
      ("3\n0 0 0\n", "0"), ("4\n5 10 15 20\n", "50"),
      ("2\n-5 5\n", "0"), ("5\n2 4 6 8 10\n", "30")]),
    ("Reverse a String", "Read one line and print it reversed.",
     "s = input()\n",
     "print(input()[::-1])\n",
     [("hello\n", "olleh"), ("abc\n", "cba"), ("a\n", "a"),
      ("racecar\n", "racecar"), ("Python\n", "nohtyP"),
      ("12345\n", "54321"), ("hello world\n", "dlrow olleh"),
      ("xyz\n", "zyx"), ("Judge\n", "egduJ"), ("ab\n", "ba")]),
    ("Count Vowels",
     "Read one line and print how many vowels (a e i o u, any case) it has.",
     "s = input()\n",
     "print(sum(1 for ch in input().lower() if ch in 'aeiou'))\n",
     [("hello\n", "2"), ("aeiou\n", "5"), ("xyz\n", "0"),
      ("Programming\n", "3"), ("AEIOU\n", "5"), ("banana\n", "3"),
      ("rhythm\n", "0"), ("Education\n", "5"), ("queue\n", "4"),
      ("bcdfg\n", "0")]),
    ("Factorial", "Read n (0 <= n <= 12) and print n! .",
     "n = int(input())\n",
     "import math\nprint(math.factorial(int(input())))\n",
     [("5\n", "120"), ("0\n", "1"), ("1\n", "1"), ("3\n", "6"),
      ("4\n", "24"), ("6\n", "720"), ("7\n", "5040"), ("10\n", "3628800"),
      ("2\n", "2"), ("8\n", "40320")]),
    ("Count Positive Numbers",
     "First line n, second line n integers. Print how many are > 0.",
     "n = int(input())\nnums = list(map(int, input().split()))\n",
     "n = int(input())\nprint(sum(1 for x in map(int, input().split())"
     " if x > 0))\n",
     [("5\n1 -2 3 0 5\n", "3"), ("3\n-1 -2 -3\n", "0"),
      ("4\n1 2 3 4\n", "4"), ("1\n0\n", "0"), ("6\n5 -5 5 -5 5 -5\n", "3"),
      ("2\n100 -100\n", "1"), ("3\n0 0 1\n", "1"),
      ("5\n-1 0 1 2 3\n", "3"), ("4\n9 8 7 6\n", "4"),
      ("2\n-9 -8\n", "0")]),
    ("Celsius to Fahrenheit",
     "Read a Celsius temperature (integer) and print Fahrenheit as an "
     "integer using F = C*9/5 + 32 (inputs give whole numbers).",
     "c = int(input())\n",
     "c = int(input())\nprint(c * 9 // 5 + 32)\n",
     [("0\n", "32"), ("100\n", "212"), ("25\n", "77"), ("-40\n", "-40"),
      ("10\n", "50"), ("20\n", "68"), ("30\n", "86"), ("5\n", "41"),
      ("40\n", "104"), ("-10\n", "14")]),
]


def _user(conn, email, name, password, role):
    row = conn.execute("SELECT id FROM users WHERE email=?",
                       (email,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO users (email,name,password_hash,role,is_verified)"
        " VALUES (?,?,?,?,1)",
        (email, name, hash_password(password), role))
    return cur.lastrowid


def seed(conn: sqlite3.Connection) -> dict:
    migrate(conn)
    admin = _user(conn, os.environ.get("ADMIN_EMAIL", "admin@judge.local"),
                  "Admin", os.environ.get("ADMIN_PASSWORD", "admin12345"),
                  "admin")
    teachers = [
        _user(conn, f"teacher{i}@judge.local", f"Teacher {i}",
              os.environ.get("TEACHER_PASSWORD", "teacher12345"), "teacher")
        for i in (1, 2)]
    students = [
        _user(conn, f"student{i}@judge.local", f"Student {i}",
              os.environ.get("STUDENT_PASSWORD", "student12345"), "student")
        for i in range(1, 11)]
    problem_ids = []
    for idx, (title, statement, starter, reference, cases) in enumerate(
            PROBLEMS):
        row = conn.execute("SELECT id FROM problems WHERE title=?",
                           (title,)).fetchone()
        if row:
            problem_ids.append(row["id"])
            continue
        cur = conn.execute(
            "INSERT INTO problems (teacher_id,title,statement,starter_code,"
            "reference_solution,published,reference_ok)"
            " VALUES (?,?,?,?,?,1,1)",
            (teachers[idx % 2], title, statement, starter, reference))
        pid = cur.lastrowid
        for j, (stdin, expected) in enumerate(cases):
            conn.execute(
                "INSERT INTO test_cases (problem_id,stdin,expected,is_public)"
                " VALUES (?,?,?,?)", (pid, stdin, expected, 1 if j < 2 else 0))
        problem_ids.append(pid)
    row = conn.execute(
        "SELECT id FROM tests WHERE access_code='DEMO2026'").fetchone()
    if row:
        test_id = row["id"]
    else:
        cur = conn.execute(
            "INSERT INTO tests (teacher_id,title,access_code,duration_minutes)"
            " VALUES (?,?,?,60)",
            (teachers[0], "Demo Test", "DEMO2026"))
        test_id = cur.lastrowid
        for pid in problem_ids[:5]:
            conn.execute(
                "INSERT OR IGNORE INTO test_problems VALUES (?,?)",
                (test_id, pid))
    conn.commit()
    # A few sample submissions (only the first time).
    if conn.execute("SELECT COUNT(*) c FROM submissions").fetchone()["c"] == 0:
        samples = [
            (students[0], problem_ids[0],
             "a, b = map(int, input().split())\nprint(a + b)\n"),
            (students[1], problem_ids[0], "print(5)\n"),  # hard-coded, flagged
            (students[2], problem_ids[2],
             "n = int(input())\nprint('Even' if n % 2 == 0 else 'Odd')\n"),
        ]
        for student_id, pid, code in samples:
            cur = conn.execute(
                "INSERT INTO submissions (student_id,problem_id,test_id,"
                "language,code) VALUES (?,?,?,'python',?)",
                (student_id, pid, test_id, code))
            conn.commit()
            judge_one(conn, cur.lastrowid)
    counts = {
        "admin": admin, "teachers": len(teachers),
        "students": len(students), "problems": len(problem_ids),
        "test_id": test_id,
    }
    return counts


def main() -> None:
    conn = connect()
    counts = seed(conn)
    print(f"Seed complete: 1 admin, {counts['teachers']} teachers, "
          f"{counts['students']} students, {counts['problems']} problems "
          f"(2 public + 8 hidden cases each), 1 test "
          f"(access code DEMO2026), sample submissions judged.")


if __name__ == "__main__":
    main()
