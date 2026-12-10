"""Accounts: teachers create a class and get a join code; students sign up with that code.

Passwords are stored only as salted hashes (werkzeug / scrypt). The signed-in user id
lives in Flask's signed session cookie; every request sets database.uid() from it.
"""
from __future__ import annotations

import secrets
import time
from functools import wraps

from flask import Blueprint, abort, g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

import syllabus
from database import execute, now, one, rows

bp = Blueprint("auth", __name__)

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I to avoid mix-ups when read aloud

# simple in-memory throttle: max failed sign-ins per address per window
_failures: dict[str, list[float]] = {}
MAX_FAILURES, WINDOW = 8, 600


def _throttled(addr: str) -> bool:
    recent = [t for t in _failures.get(addr, []) if time.time() - t < WINDOW]
    _failures[addr] = recent
    return len(recent) >= MAX_FAILURES


def new_class_code() -> str:
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if not one("SELECT id FROM classes WHERE code = ?", (code,)):
            return code


def public_user(u: dict) -> dict:
    keep = ("id", "name", "login", "role", "class_id", "course", "subjects", "goals",
            "learning_style", "daily_study_target", "screen_time_limit", "must_change_password")
    return {k: u.get(k) for k in keep}


def current_user() -> dict | None:
    return getattr(g, "user", None)


def login_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        if not current_user():
            return jsonify(error="Please sign in."), 401
        return view(*a, **kw)
    return wrapper


def teacher_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        u = current_user()
        if not u:
            return jsonify(error="Please sign in."), 401
        if u["role"] != "teacher":
            return jsonify(error="Only teachers can do that."), 403
        return view(*a, **kw)
    return wrapper


def create_user(name: str, login: str, password: str, role: str, class_id: int | None,
                must_change_password: bool = False) -> int:
    return execute(
        "INSERT INTO users (name, login, password_hash, role, class_id, created_at, must_change_password) "
        "VALUES (?,?,?,?,?,?,?) RETURNING id",
        (name, login.lower(), generate_password_hash(password), role, class_id, now(), 1 if must_change_password else 0),
    )


PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alikes (l/1, o/0) for passwords read off a sheet


def temporary_password() -> str:
    return "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(10))


def is_class_teacher(class_id: int, user_id: int) -> bool:
    return bool(one("SELECT id FROM class_teachers WHERE class_id = ? AND user_id = ?", (class_id, user_id)))


def join_class_as_teacher(class_id: int, teacher_id: int) -> None:
    """Add a teacher to a class (if not already) and switch their view to it."""
    if not is_class_teacher(class_id, teacher_id):
        execute("INSERT INTO class_teachers (class_id, user_id, created_at) VALUES (?,?,?)", (class_id, teacher_id, now()))
    execute("UPDATE users SET class_id = ? WHERE id = ?", (class_id, teacher_id))


def create_class(name: str, teacher_id: int, subjects: list[str] | None = None) -> dict:
    code = new_class_code()
    cid = execute(
        "INSERT INTO classes (name, code, teacher_id, created_at) VALUES (?,?,?,?) RETURNING id",
        (name, code, teacher_id, now()),
    )
    join_class_as_teacher(cid, teacher_id)
    add_subjects(cid, subjects or [], teacher_id)
    return {"id": cid, "name": name, "code": code}


def class_name_from(d: dict, teacher_id: int | None = None) -> str:
    """The class picked in Create Class: a course from syllabus.COURSES and a semester ('III' or
    'III Semester'), or a whole name like 'III Semester BBA'. Capitals and spaces are ignored.
    A teacher can't have the same class twice."""
    squash = lambda s: "".join(str(s or "").split()).lower()
    if d.get("course") or d.get("semester"):
        course = next((c for c in syllabus.COURSES if squash(c) == squash(d.get("course"))), None)
        if not course:
            abort(400, "Choose the class: " + ", ".join(syllabus.COURSES) + ".")
        sem = squash(d.get("semester")).removesuffix("semester").upper()
        if sem not in syllabus.SEMESTERS:
            abort(400, "Choose the semester: I to VI.")
        value = syllabus.class_name(sem, course)
    else:
        value = next((n for n in syllabus.CLASS_NAMES if squash(n) == squash(d.get("name"))), None)
        if not value:
            abort(400, "Choose the class and the semester.")
    if teacher_id and one("SELECT c.id FROM class_teachers t JOIN classes c ON c.id = t.class_id "
                          "WHERE t.user_id = ? AND c.name = ?", (teacher_id, value)):
        abort(400, f"You already have {value}. Open it from Your Classes.")
    return value


def papers_from(class_name: str, raw, required: bool = True) -> list[str]:
    """The subjects a teacher added, trimmed and de-duplicated. Any name is fine; one that matches a
    syllabus paper of the class (ignoring capitals) takes the syllabus spelling."""
    picked = clean_subjects(raw)
    if required and not picked:
        abort(400, "Add at least one subject you teach in this class.")
    by_title = {p["title"].lower(): p["title"] for p in syllabus.papers_for(class_name) or []}
    return [by_title.get(name.lower(), name) for name in picked]


def clean_subjects(raw) -> list[str]:
    """'maths,  Physics ,maths' -> ['maths', 'Physics']: trimmed, de-duplicated (ignoring case), max 60 chars."""
    items = raw.split(",") if isinstance(raw, str) else list(raw or [])
    out, seen = [], set()
    for s in items:
        s = " ".join(str(s).split())[:60]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def add_subjects(class_id: int, names: list[str], teacher_id: int) -> tuple[list[str], list[dict]]:
    """Add subjects this teacher teaches in the class. A subject belongs to one teacher per class.

    Returns (added, taken): names added, and {name, teacher} for ones the class already has.
    """
    existing = {
        r["name"].lower(): r for r in rows(
            "SELECT s.name, s.teacher_id, u.name AS teacher FROM class_subjects s "
            "LEFT JOIN users u ON u.id = s.teacher_id WHERE s.class_id = ?", (class_id,))
    }
    added, taken = [], []
    for n in clean_subjects(names):
        if n.lower() in existing:
            taken.append({"name": existing[n.lower()]["name"], "teacher": existing[n.lower()]["teacher"],
                          "mine": existing[n.lower()]["teacher_id"] == teacher_id})
            continue
        execute("INSERT INTO class_subjects (class_id, name, teacher_id, created_at) VALUES (?,?,?,?)",
                (class_id, n, teacher_id, now()))
        existing[n.lower()] = {"name": n, "teacher_id": teacher_id, "teacher": None}
        added.append(n)
    return added, taken


def _sign_in(user_id: int) -> None:
    session.clear()
    session["uid"] = user_id
    session.permanent = True


@bp.post("/api/auth/signup")
def signup():
    d = request.get_json(silent=True) or {}
    role = d.get("role")
    name = (d.get("name") or "").strip()
    login = (d.get("login") or "").strip().lower()
    password = d.get("password") or ""
    if role not in ("student", "teacher"):
        abort(400, "Choose student or teacher.")
    if not name or len(name) > 80:
        abort(400, "Please enter your name.")
    if not 3 <= len(login) <= 80 or " " in login:
        abort(400, "Use your email or student ID (no spaces) to sign in.")
    if len(password) < 8:
        abort(400, "Passwords need at least 8 characters.")
    existing = one("SELECT role, must_change_password FROM users WHERE login = ?", (login,))
    if existing:  # send them to Sign in (with their ID filled in) instead of a dead end
        added = existing["role"] == "student" and existing["must_change_password"]
        return jsonify(signin=True, login=login, error=(
            "Your teacher has already added you to Peer, so you don't need to join. Sign in with your ID and "
            "the temporary password on the sign-in slip from your teacher." if added else
            "There's already an account with that email or ID. Sign in with it instead.")), 400

    if role == "student":
        code = (d.get("class_code") or "").strip().upper()
        cls = one("SELECT * FROM classes WHERE code = ?", (code,))
        if not cls:
            abort(400, "That class code doesn't match any class. Check it with your teacher.")
        _sign_in(create_user(name, login, password, "student", cls["id"]))
        return jsonify(ok=True)

    # teachers sign up with just an account; they start classes in the app (Class → Create Class)
    _sign_in(create_user(name, login, password, "teacher", None))
    return jsonify(ok=True, teacher=True)


@bp.post("/api/auth/login")
def login():
    addr = request.remote_addr or "?"
    if _throttled(addr):
        abort(429, "Too many attempts. Wait ten minutes and try again.")
    d = request.get_json(silent=True) or {}
    u = one("SELECT * FROM users WHERE login = ?", ((d.get("login") or "").strip().lower(),))
    if not u or not check_password_hash(u["password_hash"], d.get("password") or ""):
        _failures.setdefault(addr, []).append(time.time())
        abort(400, "That email/ID and password don't match.")
    # students and teachers each have their own sign-in page (/login/student, /login/teacher)
    role = d.get("role")
    if role in ("student", "teacher") and u["role"] != role:
        other = "teacher" if role == "student" else "student"
        return jsonify(error=f"This is a {other} account. Use the {other} sign-in instead.",
                       switch=f"/login/{other}", login=u["login"]), 400
    _sign_in(u["id"])
    return jsonify(ok=True, role=u["role"])


@bp.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@bp.post("/api/auth/password")
@login_required
def change_password():
    d = request.get_json(silent=True) or {}
    u = one("SELECT password_hash FROM users WHERE id = ?", (current_user()["id"],))
    if not check_password_hash(u["password_hash"], d.get("current") or ""):
        abort(400, "Your current password isn't right.")
    if len(d.get("new") or "") < 8:
        abort(400, "New passwords need at least 8 characters.")
    if d["new"] == d.get("current"):
        abort(400, "Choose a password that's different from the one you were given.")
    execute("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (generate_password_hash(d["new"]), current_user()["id"]))
    return jsonify(ok=True)
