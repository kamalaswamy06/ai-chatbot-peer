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
            "learning_style", "daily_study_target", "screen_time_limit")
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


def create_user(name: str, login: str, password: str, role: str, class_id: int | None) -> int:
    return execute(
        "INSERT INTO users (name, login, password_hash, role, class_id, created_at) VALUES (?,?,?,?,?,?) RETURNING id",
        (name, login.lower(), generate_password_hash(password), role, class_id, now()),
    )


def new_teacher_code() -> str:
    """Eight characters, so it can't be confused with a six-letter student code."""
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        if not one("SELECT id FROM classes WHERE teacher_code = ?", (code,)):
            return code


def ensure_teacher_codes() -> None:
    """Classes made before teacher codes existed get one."""
    for c in rows("SELECT id FROM classes WHERE teacher_code IS NULL"):
        execute("UPDATE classes SET teacher_code = ? WHERE id = ?", (new_teacher_code(), c["id"]))


def is_class_teacher(class_id: int, user_id: int) -> bool:
    return bool(one("SELECT id FROM class_teachers WHERE class_id = ? AND user_id = ?", (class_id, user_id)))


def join_class_as_teacher(class_id: int, teacher_id: int) -> None:
    """Add a teacher to a class (if not already) and switch their view to it."""
    if not is_class_teacher(class_id, teacher_id):
        execute("INSERT INTO class_teachers (class_id, user_id, created_at) VALUES (?,?,?)", (class_id, teacher_id, now()))
    execute("UPDATE users SET class_id = ? WHERE id = ?", (class_id, teacher_id))


def create_class(name: str, teacher_id: int, subjects: list[str] | None = None) -> dict:
    code, tcode = new_class_code(), new_teacher_code()
    cid = execute(
        "INSERT INTO classes (name, code, teacher_code, teacher_id, created_at) VALUES (?,?,?,?,?) RETURNING id",
        (name, code, tcode, teacher_id, now()),
    )
    join_class_as_teacher(cid, teacher_id)
    add_subjects(cid, subjects or [], teacher_id)
    return {"id": cid, "name": name, "code": code, "teacher_code": tcode}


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
    if one("SELECT id FROM users WHERE login = ?", (login,)):
        abort(400, "Someone already signed up with that email or ID. Try signing in instead.")

    if role == "student":
        code = (d.get("class_code") or "").strip().upper()
        cls = one("SELECT * FROM classes WHERE code = ?", (code,))
        if not cls:
            abort(400, "That class code doesn't match any class. Check it with your teacher.")
        _sign_in(create_user(name, login, password, "student", cls["id"]))
        return jsonify(ok=True)

    # a teacher either joins a colleague's class (teacher code) or starts a new one
    tcode = (d.get("teacher_code") or "").strip().upper()
    if tcode:
        cls = one("SELECT * FROM classes WHERE teacher_code = ?", (tcode,))
        if not cls:
            abort(400, "That teacher code doesn't match any class. Ask the colleague who set it up.")
        teacher_id = create_user(name, login, password, "teacher", None)
        join_class_as_teacher(cls["id"], teacher_id)
        add_subjects(cls["id"], clean_subjects(d.get("subjects") or ""), teacher_id)
        _sign_in(teacher_id)
        return jsonify(ok=True)
    class_name = (d.get("class_name") or "").strip()
    if not class_name:
        abort(400, "Give your class a name (e.g. 'CS Year 1, Section A'), or enter a colleague's teacher code.")
    teacher_id = create_user(name, login, password, "teacher", None)
    cls = create_class(class_name, teacher_id, clean_subjects(d.get("subjects") or ""))
    _sign_in(teacher_id)
    return jsonify(ok=True, class_code=cls["code"])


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
    _sign_in(u["id"])
    return jsonify(ok=True)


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
    execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(d["new"]), current_user()["id"]))
    return jsonify(ok=True)
