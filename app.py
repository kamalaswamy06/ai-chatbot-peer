"""AI-based Virtual Peer Bot - web server (multi-user: one class, a teacher and students).

Run:            python app.py          then open http://127.0.0.1:5000
Demo class:     python app.py --demo   (creates a sample class with a teacher and students)
"""
from __future__ import annotations

import hmac
import io
import json
import os
import random
import secrets
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

ENV_PATH = Path(__file__).with_name(".env")


def load_env_file(path: Path = ENV_PATH) -> None:
    """Read KEY=value lines from .env (no extra dependency). Real env vars win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if value and not os.environ.get(key):
            os.environ[key] = value


def ensure_secret_key() -> str:
    """Session cookies are signed with this. Generated once and kept in .env so logins survive restarts."""
    key = os.environ.get("PEERBOT_SECRET_KEY", "").strip()
    if not key:
        key = secrets.token_urlsafe(48)
        with ENV_PATH.open("a", encoding="utf-8") as f:
            f.write(f"\n# Signs login cookies. Keep private; changing it signs everyone out.\nPEERBOT_SECRET_KEY={key}\n")
        os.environ["PEERBOT_SECRET_KEY"] = key
    return key


def set_timezone() -> None:
    """Peer stores and compares local times (due dates, "today", the 6 pm nudge). On Vercel the clock runs
    on UTC, so use the college's time zone there: PEERBOT_TIMEZONE, by default India Standard Time
    (written as POSIX 'IST-5:30', which needs no time-zone database). A computer keeps its own time zone."""
    tz = os.environ.get("PEERBOT_TIMEZONE", "").strip() or ("IST-5:30" if os.environ.get("VERCEL") else "")
    if tz and hasattr(time, "tzset"):  # tzset: Linux and macOS (Vercel); not on Windows
        os.environ["TZ"] = tz
        time.tzset()


load_env_file()
set_timezone()

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, send_file, session, stream_with_context

import analytics
import auth
import bot
import database
import encourage
import guides
import materials
import notifications
import screentime
import syllabus
from auth import current_user, login_required, teacher_required
from database import execute, init_db, log_activity, now, one, rows

app = Flask(__name__)
app.config.update(
    SECRET_KEY=ensure_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    MAX_CONTENT_LENGTH=21 * 1024 * 1024,  # study material: 20 MB file + form fields (other uploads: 10 MB)
)
app.register_blueprint(auth.bp)

try:
    RENAMED = init_db()
except Exception as e:
    detail = str(e).strip().splitlines()[-1] if str(e).strip() else type(e).__name__
    auth_problem = "password" in str(e).lower() or "connection" in str(e).lower()
    raise SystemExit(
        f"\nCould not set up the {database.backend()} database:\n  {detail}\n"
        + ("Check SUPABASE_DB_PASSWORD in .env (or leave it blank to use the local SQLite file).\n" if auth_problem else "")
    )
if RENAMED:
    print(f" * Upgraded to multi-user. Old single-student tables kept as: {', '.join('v1_' + t for t in RENAMED)}")


# ---------------------------------------------------------------- request setup

@app.before_request
def _load_user():
    g.user = None
    if request.endpoint in ("static", "firebase_sw", "get_syllabus"):
        return  # no database work for files
    database.begin_request_cache()
    user_id = session.get("uid")
    if user_id:
        u = one("SELECT u.*, c.name AS class_name, c.code AS class_code, c.teacher_id "
                "FROM users u LEFT JOIN classes c ON c.id = u.class_id WHERE u.id = ?", (user_id,))
        if u:
            g.user = u
            database.set_user(u["id"])
            seen = u.get("last_seen_at")
            if not seen or datetime.fromisoformat(seen) < datetime.now() - timedelta(minutes=5):
                execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (now(), u["id"]))
        else:
            session.clear()


@app.teardown_request
def _end_request(_exc):
    database.end_request_cache()


def body() -> dict:
    return request.get_json(silent=True) or {}


def need(d: dict, *keys: str) -> None:
    missing = [k for k in keys if not str(d.get(k, "")).strip()]
    if missing:
        abort(400, f"Missing: {', '.join(missing)}")


def me() -> dict:
    return current_user()


def my_class_id() -> int:
    """Students: their class. Teachers: the class they're currently viewing (must be one they teach)."""
    u = me()
    cid = u.get("class_id")
    if not cid:
        abort(400, "You're not in a class yet.")
    if u["role"] == "teacher" and not auth.is_class_teacher(cid, u["id"]):
        abort(403, "You don't teach this class.")
    return cid


def class_or_none() -> int | None:
    """my_class_id(), or None for someone who isn't in a class (say, their class was deleted): lists come back empty."""
    return my_class_id() if me().get("class_id") else None


def subjects_of(class_id: int) -> list[dict]:
    return rows(
        "SELECT s.id, s.name, s.teacher_id, u.name AS teacher_name FROM class_subjects s "
        "LEFT JOIN users u ON u.id = s.teacher_id WHERE s.class_id = ? ORDER BY LOWER(s.name)", (class_id,))


def subject_from(d: dict, required: bool = False, mine_only: bool = False, class_id: int | None = None) -> str:
    """The subject in a request, checked against the class's list (or, for teachers posting, the
    subjects they teach there). Returns the class's spelling."""
    value = " ".join(str(d.get("subject") or "").split())
    if not value:
        if required:
            abort(400, "Pick a subject.")
        return ""
    for s in subjects_of(class_id or my_class_id()):
        if s["name"].lower() == value.lower():
            if mine_only and s["teacher_id"] != me()["id"]:
                abort(403, f"{s['name']} is taught by {s['teacher_name'] or 'another teacher'} in this class. "
                           "You can post homework for your own subjects.")
            return s["name"]
    abort(400, f"“{value}” isn't one of your class's subjects. Pick one from the list.")


for code in (400, 401, 403, 404, 429):
    app.register_error_handler(code, lambda e, code=code: (jsonify(error=e.description), code))
app.register_error_handler(413, lambda e: (jsonify(error="That file is too big. Study material can be up to 20 MB, other files 10 MB."), 413))


# ---------------------------------------------------------------- pages

@app.get("/")
def index():
    if not current_user():
        return redirect("/login")
    return render_template("index.html", courses=syllabus.COURSES, semesters=syllabus.SEMESTERS)


@app.get("/login")
def login_page():
    """Choose: student or teacher. An old join link (/login?code=...) goes straight to the student page.
    Shown even when someone is signed in, so they can switch accounts (the page says who is signed in)."""
    if request.args.get("code"):
        return redirect("/login/student?code=" + quote(request.args["code"][:12]))
    return render_template("login.html", portal=None, signed_in=current_user())


@app.get("/login/<portal>")
def portal_page(portal: str):
    """Separate sign-in pages: students (sign in, join a class) and teachers (sign in, create an account).
    Already signed in as that kind of user: straight to Peer. Signed in as the other kind (say, a teacher opening
    the student page): show the page anyway, with a note; signing in here switches accounts."""
    if portal not in ("student", "teacher"):
        abort(404)
    u = current_user()
    if u and u["role"] == portal:
        return redirect("/")
    return render_template("login.html", portal=portal, signed_in=u)


@app.get("/manifest.webmanifest")
def manifest():
    """Lets phones install Peer from the browser (Add to Home Screen): full screen, with its own icon."""
    data = {
        "name": "Peer · your study assistant", "short_name": "Peer", "start_url": "/", "scope": "/",
        "display": "standalone", "background_color": "#f5f5f7", "theme_color": "#f5f5f7",
        "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
                  {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
    }
    return Response(json.dumps(data), mimetype="application/manifest+json")


@app.get("/api/me")
@login_required
def whoami():
    u = me()
    teacher = u["role"] == "teacher"
    cls = None
    if u["class_id"] and (not teacher or auth.is_class_teacher(u["class_id"], u["id"])):
        cid = u["class_id"]
        subjects = subjects_of(cid)
        for s in subjects:
            s["mine"] = s["teacher_id"] == u["id"]
        cls = {
            "id": cid, "name": u["class_name"],
            "students": one("SELECT COUNT(*) AS c FROM users WHERE class_id = ? AND role = 'student'", (cid,))["c"],
            "teachers": [r["name"] for r in rows(
                "SELECT u.name FROM class_teachers t JOIN users u ON u.id = t.user_id WHERE t.class_id = ? ORDER BY t.id", (cid,))],
            "subjects": subjects,
            "semester": syllabus.semester_of(u["class_name"]),
            "syllabus": syllabus.papers_for(u["class_name"]),  # papers suggested as subjects (None: no syllabus)
        }
        if teacher:  # the join code is only ever shown to teachers
            cls["code"] = one("SELECT code FROM classes WHERE id = ?", (cid,))["code"]
            cls["not_signed_in"] = len(_not_signed_in(cid))
    out = {"user": auth.public_user(u), "cls": cls}
    if teacher:
        out["classes"] = _my_classes(u["id"])
    return jsonify(out)


def _my_classes(teacher_id: int) -> list[dict]:
    """The teacher's classes for Class → Your Classes, with who else teaches each and whether they may delete it."""
    classes = rows(
        "SELECT c.id, c.name, c.teacher_id, (SELECT COUNT(*) FROM users s WHERE s.class_id = c.id AND s.role = 'student') AS students "
        "FROM class_teachers t JOIN classes c ON c.id = t.class_id WHERE t.user_id = ? ORDER BY LOWER(c.name)", (teacher_id,))
    others: dict[int, list[str]] = {}
    for r in rows("SELECT t.class_id, u.name FROM class_teachers t JOIN users u ON u.id = t.user_id "
                  "WHERE t.user_id <> ? AND t.class_id IN (SELECT class_id FROM class_teachers WHERE user_id = ?) ORDER BY t.id",
                  (teacher_id, teacher_id)):
        others.setdefault(r["class_id"], []).append(r["name"])
    for c in classes:
        c["others"] = others.get(c["id"], [])
        c["can_delete"] = _can_delete_class(c, teacher_id, c["others"])
        del c["teacher_id"]
    return classes


def _can_delete_class(c: dict, teacher_id: int, others: list) -> bool:
    """Only the teacher who created a class can delete it. An old class with no creator on record: its only teacher."""
    return c["teacher_id"] == teacher_id if c["teacher_id"] is not None else not others


@app.post("/api/me/join")
@login_required
def join_with_code():
    """A student who isn't in a class (say, their teacher deleted it) joins one with the code from their teacher."""
    u = me()
    if u["role"] != "student":
        abort(403, "Teachers start their classes under Class → Create Class.")
    if u["class_id"]:
        abort(400, "You're already in a class.")
    code = (body().get("code") or "").strip().upper()
    cls = one("SELECT id, name FROM classes WHERE code = ?", (code,))
    if not cls:
        abort(400, "That class code doesn't match any class. Check it with your teacher.")
    execute("UPDATE users SET class_id = ? WHERE id = ? AND class_id IS NULL", (cls["id"], u["id"]))
    log_activity("join", cls["name"])
    return jsonify(ok=True, name=cls["name"])


# ---------------------------------------------------------------- class subjects (each taught by a teacher)

@app.get("/api/class/subjects")
@login_required
def list_subjects():
    subjects = subjects_of(my_class_id())
    for s in subjects:
        s["mine"] = s["teacher_id"] == me()["id"]
    return jsonify(subjects)


@app.post("/api/class/subjects")
@teacher_required
def add_subjects():
    cls_name = one("SELECT name FROM classes WHERE id = ?", (my_class_id(),))["name"]
    names = auth.papers_from(cls_name, body().get("names") or body().get("name") or "")
    added, taken = auth.add_subjects(my_class_id(), names, me()["id"])
    if not added:
        t = taken[0]
        if t["mine"]:
            abort(400, f"You already teach {t['name']} in this class.")
        abort(400, f"{t['name']} is already taught by {t['teacher'] or 'another teacher'} in this class.")
    return list_subjects()


@app.delete("/api/class/subjects/<int:sid>")
@teacher_required
def delete_subject(sid: int):
    # Past homework, marks and study sessions keep their subject name; it just can't be picked any more.
    s = one("SELECT teacher_id FROM class_subjects WHERE id = ? AND class_id = ?", (sid, my_class_id()))
    if not s:
        abort(404)
    if s["teacher_id"] not in (None, me()["id"]):
        abort(403, "Only the teacher who teaches that subject can remove it.")
    execute("DELETE FROM class_subjects WHERE id = ?", (sid,))
    return list_subjects()


# ---------------------------------------------------------------- Subjects handled: a teacher's papers in every class

def _handled() -> dict:
    """Each class the teacher teaches, with their papers there, colleagues' papers, and syllabus papers still free."""
    uid_ = me()["id"]
    classes = rows(
        "SELECT c.id, c.name, (SELECT COUNT(*) FROM users s WHERE s.class_id = c.id AND s.role = 'student') AS students "
        "FROM class_teachers t JOIN classes c ON c.id = t.class_id WHERE t.user_id = ? ORDER BY LOWER(c.name)", (uid_,))
    posted = {(r["class_id"], r["subject"].lower()): r["n"] for r in rows(
        "SELECT class_id, subject, COUNT(*) AS n FROM class_tasks WHERE posted_by = ? AND subject <> '' "
        "GROUP BY class_id, subject", (uid_,))}
    out, total = [], 0
    for c in classes:
        syl = syllabus.papers_for(c["name"])
        codes = {p["title"].lower(): p["code"] for p in syl or []}
        subjects = subjects_of(c["id"])
        mine = [{"id": s["id"], "name": s["name"], "code": codes.get(s["name"].lower(), ""),
                 "tasks": posted.get((c["id"], s["name"].lower()), 0)} for s in subjects if s["teacher_id"] == uid_]
        taken = {s["name"].lower() for s in subjects}
        total += len(mine)
        out.append({**c, "current": c["id"] == me()["class_id"], "papers": mine,
                    "others": [{"name": s["name"], "teacher": s["teacher_name"]} for s in subjects if s["teacher_id"] != uid_],
                    # syllabus papers nobody has added yet, offered as suggestions (any name can be typed)
                    "suggest": [p for p in syl or [] if p["title"].lower() not in taken]})
    return {"classes": out, "total": total}


@app.get("/api/teacher/subjects")
@teacher_required
def handled_subjects():
    return jsonify(_handled())


@app.post("/api/teacher/subjects")
@teacher_required
def take_subject():
    d = body()
    cid = int(d.get("class_id") or 0)
    if not auth.is_class_teacher(cid, me()["id"]):
        abort(403, "You don't teach that class.")
    cls_name = one("SELECT name FROM classes WHERE id = ?", (cid,))["name"]
    added, taken = auth.add_subjects(cid, auth.papers_from(cls_name, d.get("names") or ""), me()["id"])
    if not added:
        t = taken[0]
        abort(400, f"You already teach {t['name']} in {cls_name}." if t["mine"]
              else f"{t['name']} is already taught by {t['teacher'] or 'another teacher'} in {cls_name}.")
    return jsonify(_handled())


@app.delete("/api/teacher/subjects/<int:sid>")
@teacher_required
def drop_subject(sid: int):
    # Past homework, marks and study sessions keep their subject name; it just can't be picked any more.
    s = one("SELECT class_id, teacher_id FROM class_subjects WHERE id = ?", (sid,))
    if not s or not auth.is_class_teacher(s["class_id"], me()["id"]):
        abort(404)
    if s["teacher_id"] not in (None, me()["id"]):
        abort(403, "Only the teacher who teaches that paper can remove it.")
    execute("DELETE FROM class_subjects WHERE id = ?", (sid,))
    return jsonify(_handled())


# ---------------------------------------------------------------- a teacher's classes

@app.post("/api/teacher/classes")
@teacher_required
def create_another_class():
    d = body()
    name = auth.class_name_from(d, me()["id"])  # {course, semester} from Create Class
    cls = auth.create_class(name, me()["id"], auth.papers_from(name, d.get("subjects")))
    return jsonify(id=cls["id"], code=cls["code"]), 201


# ---------------------------------------------------------------- sign-in slips

def _not_signed_in(cid: int) -> list[dict]:
    """Students who haven't chosen their own password yet (added by a teacher from a sheet)."""
    return rows("SELECT id, name, login FROM users WHERE class_id = ? AND role = 'student' AND must_change_password = 1 "
                "ORDER BY LOWER(name)", (cid,))


@app.post("/api/class/students/slips")
@teacher_required
def sign_in_slips():
    """A new temporary password for every student who hasn't signed in and chosen their own yet.
    Earlier slips for those students stop working; students who have signed in are never touched."""
    from werkzeug.security import generate_password_hash

    cid = my_class_id()
    waiting = _not_signed_in(cid)
    slips = [{**s, "password": auth.temporary_password()} for s in waiting]
    for i in range(0, len(slips), 100):  # one UPDATE per 100 students
        chunk = slips[i:i + 100]
        execute("UPDATE users SET password_hash = CASE id " + " ".join(["WHEN ? THEN ?"] * len(chunk))
                + " END WHERE must_change_password = 1 AND id IN (" + ",".join("?" * len(chunk)) + ")",
                tuple(v for s in chunk for v in (s["id"], generate_password_hash(s["password"])))
                + tuple(s["id"] for s in chunk))
    log_activity("slips", f"{len(slips)} students")
    return jsonify(slips=[{"name": s["name"], "login": s["login"], "password": s["password"]} for s in slips])


# ---------------------------------------------------------------- add students from an Excel / CSV sheet

ROSTER_MAX_ROWS = 500
_LOGIN_WORDS = {"email", "e-mail", "mail", "id", "usn", "roll", "reg", "registration", "register", "enrollment",
                "enrolment", "login", "username", "userid"}


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():  # 2210 typed as a number comes back as 2210.0
        v = int(v)
    return " ".join(str(v).split())


def _read_sheet(upload) -> list[list[str]]:
    """Rows of cell text from an .xlsx or .csv upload."""
    import csv

    name = (upload.filename or "").lower()
    data = upload.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        abort(400, "That sheet is too big (over 2 MB).")
    if name.endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
            return [[_cell(v) for v in row] for row in ws.iter_rows(values_only=True)]
        except Exception:
            abort(400, "That Excel file couldn't be read. Save it again as .xlsx and retry.")
    if name.endswith(".csv"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        return [[_cell(v) for v in row] for row in csv.reader(io.StringIO(text))]
    if name.endswith(".xls"):
        abort(400, "That's the old .xls format. In Excel use File, Save As, Excel Workbook (.xlsx), then upload that.")
    abort(400, "Upload an Excel sheet (.xlsx) or a CSV file.")


def _roster_columns(header: list[str]) -> dict | None:
    """Find the name / login / password columns from a header row, or None if it isn't one."""
    cols = {}
    for i, h in enumerate(header):
        words = set(h.lower().replace(".", " ").replace("/", " ").replace("_", " ").replace(":", " ").split())
        if "password" in words:
            cols.setdefault("password", i)
        elif words & _LOGIN_WORDS:
            cols.setdefault("login", i)
        elif "name" in words:
            cols.setdefault("name", i)
    return cols if {"name", "login"} <= cols.keys() else None


def _parse_roster(rows_in: list[list[str]], class_id: int) -> list[dict]:
    # keep the spreadsheet's own row numbers (1-based) so problems point at the right row in Excel
    numbered = [(i, r) for i, r in enumerate(rows_in, start=1) if any(r)]
    if not numbered:
        abort(400, "No students found in that sheet.")
    cols = _roster_columns(numbered[0][1])
    if cols:
        numbered = numbered[1:]
    else:  # no header: column A is the name, B the email/ID, C an optional password
        cols = {"name": 0, "login": 1, "password": 2}
    rows_in = [r for _, r in numbered]
    if not rows_in:
        abort(400, "No students found in that sheet.")
    if len(rows_in) > ROSTER_MAX_ROWS:
        abort(400, f"That's more than {ROSTER_MAX_ROWS} students. Split the sheet and upload it in parts.")
    get = lambda r, k: r[cols[k]] if k in cols and cols[k] < len(r) else ""
    existing = {r["login"]: r for r in rows(
        "SELECT login, role, class_id FROM users WHERE login IN (" + ",".join("?" * len(rows_in)) + ")",
        tuple(get(r, "login").lower() for r in rows_in))}
    seen, out = set(), []
    for n, r in numbered:
        name, login, password = get(r, "name")[:80], get(r, "login").lower(), get(r, "password")
        row = {"row": n, "name": name, "login": login, "has_password": bool(password)}
        if not name:
            row.update(status="error", error="Name is missing.")
        elif not login:
            row.update(status="error", error="Email or student ID is missing.")
        elif not 3 <= len(login) <= 80 or " " in login:
            row.update(status="error", error="Email or student ID must be 3-80 characters with no spaces.")
        elif password and len(password) < 8:
            row.update(status="error", error="Password must be at least 8 characters (or leave it blank).")
        elif login in seen:
            row.update(status="error", error="Appears twice in this sheet.")
        elif login in existing:
            e = existing[login]
            if e["role"] == "student" and e["class_id"] == class_id:
                row.update(status="already", error="Already in this class.")
            elif e["role"] == "student" and e["class_id"] is None:  # their class was deleted; they decide where to go
                row.update(status="error", error="Already has a Peer account, without a class. Ask them to sign in and join with this class's code.")
            else:
                row.update(status="error", error="Already used by another account.")
        else:
            row.update(status="new", password=password)
        seen.add(login)
        out.append(row)
    return out


@app.post("/api/class/students/import")
@teacher_required
def import_students():
    """Preview (default) or create (confirm=1) student accounts from an uploaded sheet."""
    cid = my_class_id()
    upload = request.files.get("file")
    if not upload or not upload.filename:
        abort(400, "Choose an Excel or CSV file first.")
    parsed = _parse_roster(_read_sheet(upload), cid)
    counts = {k: sum(1 for r in parsed if r["status"] == k) for k in ("new", "already", "error")}
    if request.form.get("confirm") != "1":
        for r in parsed:
            r.pop("password", None)
        return jsonify(preview=True, rows=parsed, counts=counts)
    created = []
    for r in parsed:
        if r["status"] != "new":
            continue
        password = r["password"] or auth.temporary_password()
        auth.create_user(r["name"], r["login"], password, "student", cid, must_change_password=True)
        created.append({"name": r["name"], "login": r["login"],
                        # a generated password is shown to the teacher this one time; one from their own sheet they already have
                        "password": None if r["password"] else password})
    log_activity("import", f"{len(created)} students")
    return jsonify(preview=False, created=created, counts=counts, rows=[{k: v for k, v in r.items() if k != "password"} for r in parsed])


@app.get("/api/class/students/template")
@teacher_required
def students_template():
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(["Name", "Student ID or email", "Password (optional)"])
    for c in ws[1]:
        c.font = Font(bold=True)
    ws.append(["Chitra Nagaraj", "U03BB24S0001", ""])
    ws.append(["Deepak Rao", "deepak.rao@example.com", ""])
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].width = 22
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="peer-students-template.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.post("/api/teacher/classes/<int:cid>/switch")
@teacher_required
def switch_class(cid: int):
    if not auth.is_class_teacher(cid, me()["id"]):
        abort(403, "You don't teach that class.")
    execute("UPDATE users SET class_id = ? WHERE id = ?", (cid, me()["id"]))
    return jsonify(ok=True)


@app.delete("/api/teacher/classes/<int:cid>")
@teacher_required
def delete_class(cid: int):
    """Delete a class the teacher created, when they no longer need it. Its subjects, homework, mark sheets,
    discussions and study material go with it (ON DELETE CASCADE) and its join code stops working.
    Its students keep their accounts, without a class (they can join another with its code), unless the
    teacher chooses to delete their accounts too."""
    c = one("SELECT id, name, teacher_id FROM classes WHERE id = ?", (cid,))
    if not c or not auth.is_class_teacher(cid, me()["id"]):
        abort(404)
    others = [r["user_id"] for r in rows("SELECT user_id FROM class_teachers WHERE class_id = ? AND user_id <> ?", (cid, me()["id"]))]
    if not _can_delete_class(c, me()["id"], others):
        abort(403, "Only the teacher who created this class can delete it.")
    d = body()
    student_ids = [r["id"] for r in rows("SELECT id FROM users WHERE class_id = ? AND role = 'student'", (cid,))]
    choice = d.get("students") or "keep"
    if choice not in ("keep", "delete"):
        abort(400, "Choose whether to keep the students' accounts.")
    if student_ids and (d.get("confirm") or "").strip().lower() != "delete":
        abort(400, 'Type "delete" to confirm.')
    viewing = [r["id"] for r in rows("SELECT id FROM users WHERE class_id = ? AND role = 'teacher'", (cid,))]

    # The class first: if anything after this fails, the students are simply left without a class (the
    # "keep" outcome), never deleted by mistake.
    execute("UPDATE users SET class_id = NULL WHERE class_id = ?", (cid,))  # what ON DELETE SET NULL does anyway
    execute("DELETE FROM classes WHERE id = ?", (cid,))
    deleted = 0
    if choice == "delete" and student_ids:  # their chats, study history and marks go with them (ON DELETE CASCADE)
        deleted = execute(f"DELETE FROM users WHERE role = 'student' AND class_id IS NULL AND id IN ({','.join('?' * len(student_ids))})",
                          tuple(student_ids))
    for t in viewing:  # teachers who had it open now see another class they teach, if they have one
        nxt = one("SELECT c.id FROM class_teachers t JOIN classes c ON c.id = t.class_id WHERE t.user_id = ? "
                  "ORDER BY LOWER(c.name) LIMIT 1", (t,))
        if nxt:
            execute("UPDATE users SET class_id = ? WHERE id = ? AND class_id IS NULL", (nxt["id"], t))
    log_activity("class_deleted", f"{c['name']} ({len(student_ids)} students, {deleted} accounts deleted)")
    return jsonify(ok=True, name=c["name"], students=len(student_ids), students_deleted=deleted)


@app.get("/api/syllabus")
def get_syllabus():
    """The classes and core papers to choose from (Class → Create Class)."""
    return jsonify(syllabus.as_json())


@app.get("/api/status")
@login_required
def status():
    return jsonify(ai=bot.status(), database=database.backend(), push=notifications.status(me()["id"]))


# ---------------------------------------------------------------- push notifications (Firebase)

@app.get("/firebase-messaging-sw.js")
def firebase_sw():
    # served from the site root so the service worker can control the whole app
    return Response(notifications.service_worker_js(), mimetype="application/javascript",
                    headers={"Cache-Control": "no-cache"})


@app.get("/api/push/config")
@login_required
def push_config():
    if not notifications.client_enabled():
        return jsonify(enabled=False)
    return jsonify(enabled=True, config=notifications.WEB_CONFIG, vapidKey=notifications.VAPID_KEY,
                   sdkVersion=notifications.FIREBASE_JS_VERSION)


@app.post("/api/push/register")
@login_required
def push_register():
    d = body()
    need(d, "token")
    notifications.register_token(me()["id"], d["token"].strip())
    return jsonify(notifications.status(me()["id"]))


@app.post("/api/push/test")
@login_required
def push_test():
    if not notifications.server_enabled():
        abort(400, "Push isn't set up on the server yet: it needs the FIREBASE_SERVICE_ACCOUNT setting "
                   "(the key file's name in .env, or on Vercel the file's contents).")
    sent = notifications.send([me()["id"]], "Testing, testing", "If you can read this, reminders will reach you.", "/")
    if not sent:
        abort(400, notifications.status()["last_error"] or "No device got it. Turn on notifications first.")
    return jsonify(sent=sent)


def _cron_only() -> None:
    """Scheduled calls send the CRON_SECRET setting as a Bearer token; without that setting nobody can call."""
    secret = os.environ.get("CRON_SECRET", "").strip()
    if not secret or not hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {secret}".encode()):
        abort(401, "Not allowed.")


@app.get("/api/cron/reminders")
def cron_reminders():
    """Vercel Cron (vercel.json) calls this once a day, after the 6 pm nudge hour: deadline reminders and the
    daily nudge, by push. (Running `python app.py` does the same every minute by itself.)"""
    _cron_only()
    if not notifications.server_enabled():
        return jsonify(ok=False, reason="Push isn't set up on the server (FIREBASE_SERVICE_ACCOUNT).")
    notifications.check_and_send()
    return jsonify(ok=True)


@app.get("/api/cron/away")
def cron_away():
    """Reminders for students away from Peer on a phone, at 2, 5, 10... minutes (20 s, 1 min... in a focus
    session). On Vercel a job in the Supabase database calls this every few seconds while anyone is away
    (see README); running `python app.py` does it by itself."""
    _cron_only()
    return jsonify(ok=True, sent=notifications.send_away_reminders())


# ---------------------------------------------------------------- profile

PROFILE_FIELDS = ("name", "course", "goals", "learning_style")  # subjects come from the class; the study goal and screen limit are standard


@app.get("/api/profile")
@login_required
def get_profile():
    return jsonify(auth.public_user(analytics.profile()))


@app.post("/api/profile")
@login_required
def save_profile():
    d = body()
    fields = {k: d[k] for k in PROFILE_FIELDS if k in d}
    if "name" in fields and not str(fields["name"]).strip():
        abort(400, "Your name can't be empty.")
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        execute(f"UPDATE users SET {sets} WHERE id = ?", (*fields.values(), me()["id"]))
    return get_profile()


# ---------------------------------------------------------------- chat (academic Q&A, guidance, 24/7)

@app.get("/api/chat")
@login_required
def chat_history():
    return jsonify(rows("SELECT id, role, content, created_at FROM messages WHERE user_id = ? ORDER BY id DESC LIMIT 60",
                        (me()["id"],))[::-1])


@app.post("/api/chat")
@login_required
def chat():
    d = body()
    need(d, "message")
    user_id = me()["id"]
    text = d["message"].strip()[:8000]
    execute("INSERT INTO messages (user_id, role, content, created_at) VALUES (?, 'user', ?, ?)", (user_id, text, now()))
    log_activity("chat", text[:80])

    def generate():
        parts = []
        with database.as_user(user_id):
            for chunk in bot.stream_reply(text):
                parts.append(chunk)
                yield chunk
        execute("INSERT INTO messages (user_id, role, content, created_at) VALUES (?, 'assistant', ?, ?)",
                (user_id, "".join(parts), now()))

    return Response(stream_with_context(generate()), mimetype="text/plain; charset=utf-8",
                    headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})


@app.delete("/api/chat")
@login_required
def clear_chat():
    execute("DELETE FROM messages WHERE user_id = ?", (me()["id"],))
    return jsonify(ok=True)


# ---------------------------------------------------------------- tasks: private + class homework

def _with_progress(tasks: list[dict]) -> list[dict]:
    """Add class progress ("3 of 6 done") and, for assignments, this student's submission and marks."""
    cid = me().get("class_id")
    if not cid:
        return tasks
    prog = analytics.class_progress(cid)
    items = {r["class_task_id"]: r for r in rows(
        "SELECT id, class_task_id, max_score FROM assessment_items WHERE class_id = ? AND class_task_id IS NOT NULL", (cid,))}
    subs = {r["class_task_id"]: r for r in rows(
        "SELECT id, class_task_id, body, file_name, file_size, submitted_at FROM submissions WHERE user_id = ?", (me()["id"],))}
    marks = {r["item_id"]: r for r in rows("SELECT item_id, score, remarks FROM marks WHERE user_id = ?", (me()["id"],))}
    for t in tasks:
        if t["source"] != "class":
            continue
        t["class_done"] = prog["done"].get(t["id"], 0)
        t["class_size"] = prog["students"]
        item = items.get(t["id"])
        m = marks.get(item["id"]) if item else None
        if _is_hand_in(t, item):  # submitted; max_score is None until the teacher sets the marks
            t["assignment"] = {"item_id": item["id"] if item else None, "max_score": item["max_score"] if item else None}
            sub = subs.get(t["id"])
            if sub:
                sub["late"] = sub["submitted_at"] > t["due_at"]
                t["submission"] = sub
        elif item:  # e.g. a test with a mark sheet
            t["max_score"] = item["max_score"]
        if m and m["score"] is not None:
            t["mark"] = m
    return tasks


@app.get("/api/tasks")
@login_required
def list_tasks():
    return jsonify(_with_progress(analytics.my_tasks()))


HAND_IN_KINDS = ("assignment", "project")  # posted by a teacher: students submit, the teacher marks
# the mark sheet a task gets in Review and Assign Marks (class events have none)
TASK_SHEET_KIND = {"assignment": "assignment", "project": "project", "exam": "internal"}


def _is_hand_in(t: dict, sheet: dict | None = None) -> bool:
    """Students submit this: an assignment or project a teacher posted (or one that already has its sheet)."""
    if t["kind"] not in HAND_IN_KINDS:
        return False
    if sheet:
        return True
    role = t.get("posted_by_role")
    if role is None and t.get("posted_by"):
        role = (one("SELECT role FROM users WHERE id = ?", (t["posted_by"],)) or {}).get("role")
    return role == "teacher"


def _post_class_item(d: dict, kind_default: str) -> int:
    u = me()
    cid = my_class_id()
    if u["role"] == "teacher" and d.get("class_id"):  # Create Task lists the papers of all the teacher's classes
        try:
            cid = int(d["class_id"])
        except (TypeError, ValueError):
            abort(400, "Pick one of your classes.")
        if not auth.is_class_teacher(cid, u["id"]):
            abort(403, "You don't teach that class.")
    need(d, "title", "due_at")
    title = d["title"].strip()
    kind = d.get("kind") or kind_default
    subject = subject_from(d, mine_only=u["role"] == "teacher", class_id=cid)
    graded = u["role"] == "teacher" and kind in HAND_IN_KINDS  # students hand these in and the teacher marks them
    if graded and not subject:
        abort(400, f"Pick the paper this {'project' if kind == 'project' else 'assignment'} is for.")
    # the mark sheet ("Marks out of") is made later under Review and Assign Marks, unless given now
    sheet_now = graded and d.get("max_score") not in (None, "")
    max_score = max_score_from(d) if sheet_now else None
    tid = execute(
        "INSERT INTO class_tasks (class_id, posted_by, title, kind, subject, details, due_at, created_at) "
        "VALUES (?,?,?,?,?,?,?,?) RETURNING id",
        (cid, u["id"], title, kind, subject, (d.get("details") or "").strip(), d["due_at"], now()),
    )
    if sheet_now:
        execute("INSERT INTO assessment_items (class_id, teacher_id, class_task_id, kind, subject, title, max_score, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (cid, u["id"], tid, kind, subject, title, max_score, now()))
    due = datetime.fromisoformat(d["due_at"])
    when = due.strftime("%A %d %b, %H:%M")
    if u["role"] == "teacher":  # Peer also shows it, with study material, the next time each student opens it
        word = encourage.TASK_WORD.get(kind, "task")
        notifications.notify_class(cid, f"New {word} from {u['name']}",
                                   f"{title}{f' ({subject})' if subject else ''}, {'due' if kind in HAND_IN_KINDS else 'on'} {when}. "
                                   + ("Open Peer for study material and help getting started. You've got this." if kind != "event" else ""),
                                   "/#planner")
    else:
        notifications.notify_class(cid, f"{u['name']} shared: {title}", f"For {when}. It's on your Plan page.",
                                   "/#planner", exclude=u["id"])
    log_activity("post", f"shared {title}"[:80])
    return tid


@app.post("/api/tasks")
@login_required
def add_task():
    d = body()
    need(d, "title", "due_at")
    if d.get("share"):
        tid = _post_class_item(d, "study")
        return jsonify(key=f"c{tid}"), 201
    tid = execute(
        "INSERT INTO tasks (user_id, title, kind, subject, due_at, created_at) VALUES (?,?,?,?,?,?) RETURNING id",
        (me()["id"], d["title"].strip(), d.get("kind", "assignment"), subject_from(d), d["due_at"], now()),
    )
    return jsonify(key=f"p{tid}"), 201


def _parse_key(key: str) -> tuple[str, int]:
    if len(key) < 2 or key[0] not in "pc" or not key[1:].isdigit():
        abort(404)
    return key[0], int(key[1:])


def _class_item(tid: int) -> dict:
    t = one("SELECT * FROM class_tasks WHERE id = ? AND class_id = ?", (tid, my_class_id()))
    if not t:
        abort(404)
    return t


@app.patch("/api/tasks/<key>")
@login_required
def update_task(key: str):
    kind, tid = _parse_key(key)
    done = 1 if body().get("done") else 0
    if kind == "p":
        if not execute("UPDATE tasks SET done = ? WHERE id = ? AND user_id = ?", (done, tid, me()["id"])):
            abort(404)
        task = one("SELECT title, kind, due_at FROM tasks WHERE id = ?", (tid,))
    else:
        task = _class_item(tid)
        if _is_hand_in(task, one("SELECT id FROM assessment_items WHERE class_task_id = ?", (tid,))):
            abort(400, "Submit your work for this instead of ticking it off.")
        execute(
            "INSERT INTO class_task_status (class_task_id, user_id, done, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT (class_task_id, user_id) DO UPDATE SET done = excluded.done, updated_at = excluded.updated_at",
            (tid, me()["id"], done, now()),
        )
    message = None
    if done:
        log_activity("task_done", task["title"])
        if me()["role"] == "student":  # praise when it's on time, kind words when it's late
            message = encourage.done_message(me()["id"], task)
    return jsonify(ok=True, message=message)


@app.delete("/api/tasks/<key>")
@login_required
def delete_task(key: str):
    kind, tid = _parse_key(key)
    if kind == "p":
        execute("DELETE FROM tasks WHERE id = ? AND user_id = ?", (tid, me()["id"]))
    else:
        t = _class_item(tid)
        poster = one("SELECT role FROM users WHERE id = ?", (t["posted_by"],)) if t["posted_by"] else None
        mine = t["posted_by"] == me()["id"]
        # teachers can also tidy up what students shared, but not a colleague's homework
        teacher_tidying = me()["role"] == "teacher" and (poster is None or poster["role"] == "student")
        if not (mine or teacher_tidying):
            abort(403, "Only the person who posted it can remove it.")
        execute("DELETE FROM class_tasks WHERE id = ?", (tid,))
    return jsonify(ok=True)


# ---------------------------------------------------------------- class & teacher

@app.get("/api/class/upcoming")
@login_required
def class_upcoming():
    """Everything posted to the class from a week ago onwards: what everyone has coming up."""
    cid = class_or_none()
    if not cid:
        return jsonify([])
    items = rows(
        "SELECT ct.*, u.name AS posted_by_name, u.role AS posted_by_role FROM class_tasks ct "
        "LEFT JOIN users u ON u.id = ct.posted_by WHERE ct.class_id = ? AND ct.due_at >= ? ORDER BY ct.due_at",
        (cid, (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")),
    )
    prog = analytics.class_progress(cid)
    for t in items:
        t["class_done"] = prog["done"].get(t["id"], 0)
        t["class_size"] = prog["students"]
    return jsonify(items)


@app.post("/api/class/homework")
@teacher_required
def post_homework():
    tid = _post_class_item(body(), "assignment")
    return jsonify(key=f"c{tid}"), 201


@app.get("/api/teacher/homework")
@teacher_required
def teacher_homework():
    cid = my_class_id()
    students = rows("SELECT id, name FROM users WHERE class_id = ? AND role = 'student' ORDER BY name", (cid,))
    items = rows(
        "SELECT ct.*, u.name AS posted_by_name, u.role AS posted_by_role FROM class_tasks ct "
        "LEFT JOIN users u ON u.id = ct.posted_by WHERE ct.class_id = ? ORDER BY ct.due_at DESC", (cid,))
    done = {}
    for r in rows("SELECT s.class_task_id, s.user_id FROM class_task_status s JOIN class_tasks ct ON ct.id = s.class_task_id "
                  "WHERE ct.class_id = ? AND s.done = 1", (cid,)):
        done.setdefault(r["class_task_id"], set()).add(r["user_id"])
    sheets = {r["class_task_id"]: r for r in rows(
        "SELECT id, class_task_id, max_score FROM assessment_items WHERE class_id = ? AND class_task_id IS NOT NULL", (cid,))}
    marked = {r["item_id"]: r["n"] for r in rows(
        "SELECT m.item_id, COUNT(*) AS n FROM marks m JOIN assessment_items i ON i.id = m.item_id "
        "WHERE i.class_id = ? AND m.score IS NOT NULL GROUP BY m.item_id", (cid,))}
    for t in items:
        finished = done.get(t["id"], set())
        t["done_names"] = [s["name"] for s in students if s["id"] in finished]
        t["pending_names"] = [s["name"] for s in students if s["id"] not in finished]
        t["mine"] = t["posted_by"] == me()["id"]
        t["can_remove"] = t["mine"] or t["posted_by_role"] in (None, "student")
        sheet = sheets.get(t["id"])
        t["hand_in"] = _is_hand_in(t, sheet)  # "done" means submitted
        t["markable"] = t["mine"] and t["kind"] in TASK_SHEET_KIND
        if sheet:  # its mark sheet, made under Review and Assign Marks
            t["assignment"] = {"item_id": sheet["id"], "max_score": sheet["max_score"], "marked": marked.get(sheet["id"], 0)}
    return jsonify(items=items, students=len(students))


@app.post("/api/teacher/homework/<int:tid>/sheet")
@teacher_required
def task_sheet(tid: int):
    """Review and Assign Marks: "Marks out of" + Create sheet for a task this teacher posted."""
    t = one("SELECT * FROM class_tasks WHERE id = ? AND class_id = ?", (tid, my_class_id()))
    if not t:
        abort(404)
    if t["posted_by"] != me()["id"]:
        abort(403, "Only the teacher who posted this task can make its mark sheet.")
    if t["kind"] not in TASK_SHEET_KIND:
        abort(400, "Class events don't have marks.")
    if one("SELECT id FROM assessment_items WHERE class_task_id = ?", (tid,)):
        abort(400, "This task already has a mark sheet.")
    d = body()
    max_score = max_score_from(d)
    subject = t["subject"]
    if not subject:  # a test posted without a paper: choose it now
        subject = subject_from(d, required=True, mine_only=True)
        execute("UPDATE class_tasks SET subject = ? WHERE id = ?", (subject, tid))
    iid = execute("INSERT INTO assessment_items (class_id, teacher_id, class_task_id, kind, subject, title, max_score, created_at) "
                  "VALUES (?,?,?,?,?,?,?,?) RETURNING id",
                  (t["class_id"], me()["id"], tid, TASK_SHEET_KIND[t["kind"]], subject, t["title"], max_score, now()))
    return jsonify(id=iid), 201


@app.get("/api/teacher/roster")
@teacher_required
def roster():
    """Each student's signals (risk, engagement, activity). Never their chats."""
    cid = my_class_id()
    students = rows("SELECT id FROM users WHERE class_id = ? AND role = 'student'", (cid,))
    mine = [s["name"] for s in subjects_of(cid) if s["teacher_id"] == me()["id"]]
    out = []
    if students:
        with database.read_snapshot([s["id"] for s in students], class_id=cid):
            for s in students:
                with database.as_user(s["id"]):
                    out.append(analytics.student_summary(mine))
    order = {"high": 0, "moderate": 1, "low": 2}
    out.sort(key=lambda s: (order[s["risk"]["level"]], -s["risk"]["points"], s["name"]))
    return jsonify(out)


@app.post("/api/class/new-code")
@teacher_required
def new_code():
    code = auth.new_class_code()
    execute("UPDATE classes SET code = ? WHERE id = ?", (code, my_class_id()))
    return jsonify(code=code)


# ---------------------------------------------------------------- focus & digital habits

@app.post("/api/sessions")
@login_required
def add_session():
    d = body()
    minutes = int(d.get("minutes", 0))
    if not 0 < minutes <= 600:
        abort(400, "minutes must be between 1 and 600")
    subject = subject_from(d)
    execute("INSERT INTO study_sessions (user_id, subject, minutes, distractions, created_at) VALUES (?,?,?,?,?)",
            (me()["id"], subject, minutes, int(d.get("distractions", 0)), now()))
    log_activity("study", subject, minutes)
    return jsonify(analytics.focus_stats()), 201


# ---------------------------------------------------------------- screen time from the Peer Focus browser extension
# Students link a browser on the Focus page; the extension (extension/) then sends time on the
# social media, video and game sites in extension/sites.json. See screentime.py.

def _student_only() -> None:
    if me()["role"] != "student":
        abort(403, "Screen time tracking is for students.")


@app.get("/api/screen")
@login_required
def screen_summary():
    _student_only()
    return jsonify(screentime.summary(me()["id"]))


def _away_seconds(d: dict) -> int:
    try:
        seconds = int(float(d.get("seconds") or 0))
    except (TypeError, ValueError):
        abort(400, "seconds required")
    if not screentime.AWAY_MIN_SECONDS <= seconds <= screentime.AWAY_MAX_SECONDS:
        abort(400, "That's not a time away Peer counts.")
    return seconds


@app.post("/api/away")
@login_required
def away_returned():
    """The student came back to Peer after `seconds` on other sites or apps: today's totals, and the note to show."""
    _student_only()
    d = body()
    seconds = _away_seconds(d)
    left = d.get("focus_left")
    left = int(left) if isinstance(left, (int, float)) and 0 < left <= 4 * 3600 else None
    today = screentime.record_away(me()["id"], seconds, bool(d.get("focus")))
    return jsonify({**today, "message": screentime.back_message(me()["id"], seconds, bool(d.get("focus")), left, today)})


@app.post("/api/away/nudge")
@login_required
def away_nudge():
    """The student has been away from Peer for `seconds`: an encouraging notification to show."""
    _student_only()
    d = body()
    left = d.get("focus_left")
    left = int(left) if isinstance(left, (int, float)) and 0 < left <= 4 * 3600 else None
    return jsonify(nudge=screentime.away_nudge(me()["id"], _away_seconds(d), bool(d.get("focus")), left))


@app.get("/api/away/leaving")
@login_required
def away_leaving():
    """The heads-up to show the instant the student leaves Peer, fetched ahead of time."""
    _student_only()
    return jsonify(screentime.leaving_messages(me()["id"]))


@app.post("/api/away/left")
@login_required
def away_left():
    """The page showed the heads-up as the student left: keep a note of it."""
    _student_only()
    d = body()
    screentime.record_leaving(me()["id"], d.get("title") or "", d.get("body") or "")
    return jsonify(ok=True)


# On a phone: the phone pauses Peer's page while another app is in front, so the page can't remind the
# student itself. It tells the server as they leave (navigator.sendBeacon, sent as text) and as they come back.

@app.post("/api/away/start")
@login_required
def away_start():
    """The student just left Peer on their phone: the heads-up by push now, and reminders until they're back."""
    _student_only()
    d = request.get_json(force=True, silent=True) or {}  # a beacon's body comes as text/plain
    token = str(d.get("token") or "")[:4096]
    left = d.get("focus_left")
    left = int(left) if isinstance(left, (int, float)) and 0 < left <= 4 * 3600 else None
    started = bool(token) and notifications.away_started(me()["id"], token, bool(d.get("focus")), left)
    return jsonify(ok=True, push=started)


@app.post("/api/away/end")
@login_required
def away_end():
    """Back in Peer on the phone: stop the reminders."""
    _student_only()
    screentime.close_away(me()["id"])
    return jsonify(ok=True)


@app.post("/api/screen/link-code")
@login_required
def screen_link_code():
    _student_only()
    return jsonify({**screentime.new_link_code(me()["id"]), "server": request.host_url.rstrip("/")})


@app.delete("/api/screen/devices/<int:did>")
@login_required
def screen_unlink(did: int):
    _student_only()
    if not one("SELECT id FROM ext_devices WHERE id = ? AND user_id = ?", (did, me()["id"])):
        abort(404)
    screentime.unlink(did)
    return jsonify(screentime.summary(me()["id"]))


@app.get("/extension.zip")
@login_required
def extension_zip():
    """The extension as a folder to load in Edge or Chrome, already pointing at this Peer."""
    import json
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(screentime.EXTENSION_DIR.rglob("*")):
            if f.is_file() and f.name != "config.json":
                z.write(f, "peer-focus/" + f.relative_to(screentime.EXTENSION_DIR).as_posix())
        z.writestr("peer-focus/config.json", json.dumps({"server": request.host_url.rstrip("/")}))
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="peer-focus-extension.zip", mimetype="application/zip")


# The extension's own endpoints: it signs in with its token (Authorization header), never cookies,
# so pages on other sites can't act for a student and any origin may call them.
@app.after_request
def _extension_cors(resp):
    if request.path.startswith("/api/ext/"):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        resp.headers["Access-Control-Max-Age"] = "86400"
    return resp


def _ext_device() -> dict:
    h = request.headers.get("Authorization", "")
    dev = screentime.device_for(h[7:].strip() if h.startswith("Bearer ") else "")
    if not dev:
        abort(401, "This browser isn't linked to Peer. Link it again from the Focus page.")
    return dev


@app.post("/api/ext/link")
def ext_link():
    addr = request.remote_addr or "?"
    if auth._throttled(addr):
        abort(429, "Too many tries. Wait ten minutes and try again.")
    out = screentime.link(body().get("code"), body().get("browser"))
    if not out:
        auth._failures.setdefault(addr, []).append(time.time())
        abort(400, "That link code isn't right or has run out. Get a new one on the Focus page in Peer.")
    return jsonify(out)


@app.post("/api/ext/usage")
def ext_usage():
    dev = _ext_device()
    d = body()
    if not screentime.valid_day(d.get("day")):
        abort(400, "That day is out of range.")
    sites = d.get("sites")
    if not isinstance(sites, list) or len(sites) > 200:
        abort(400, "Send a list of sites.")
    screentime.record(dev, d["day"], sites)
    return jsonify(ok=True, minutes=screentime.minutes_on(dev["user_id"], d["day"]),
                   nudge=screentime.nudge_if_due(dev["user_id"], d["day"]))


@app.post("/api/ext/arrive")
def ext_arrive():
    """The student just switched to one of the listed sites: a kind heads-up to show (or none, if one
    went out a few minutes ago)."""
    dev = _ext_device()
    d = body()
    site = str(d.get("site") or "").lower()
    if site not in screentime.SITES:
        abort(400, "That isn't one of the listed sites.")
    day = d.get("day") if screentime.valid_day(d.get("day")) else date.today().isoformat()
    execute("UPDATE ext_devices SET last_seen_at = ? WHERE id = ?", (now(), dev["id"]))
    return jsonify(nudge=screentime.arrival_nudge(dev["user_id"], site, day))


@app.post("/api/ext/unlink")
def ext_unlink():
    screentime.unlink(_ext_device()["id"])
    return jsonify(ok=True)


# ---------------------------------------------------------------- progress

@app.get("/api/assessments")
@login_required
def list_assessments():
    """The student's marks, newest first. All marks are entered by teachers."""
    out = analytics.my_marks()[::-1]
    for m in out:
        m["kind_label"] = analytics.KIND_LABEL.get(m["kind"], m["kind"])
    return jsonify(out)


# ---------------------------------------------------------------- assignment submissions

ALLOWED_UPLOADS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".heic", ".doc", ".docx", ".ppt", ".pptx", ".xls",
                   ".xlsx", ".txt", ".c", ".cpp", ".h", ".py", ".java", ".zip"}
MAX_UPLOAD = 10 * 1024 * 1024


def _upload_fields(upload, allowed=ALLOWED_UPLOADS, limit: int = MAX_UPLOAD,
                   wrong_type: str = "That type of file can't be uploaded. Use PDF, Word, PowerPoint, Excel, an image, "
                                     "a text or code file, or ZIP.") -> tuple[str, str, int, bytes]:
    """(name, type, size, bytes) of an uploaded file: an allowed type, not empty, not over the limit."""
    name = os.path.basename(upload.filename.replace("\\", "/"))[:120] or "file"
    if os.path.splitext(name)[1].lower() not in allowed:
        abort(400, wrong_type)
    data = upload.read(limit + 1)
    if len(data) > limit:
        abort(400, f"That file is too big. The limit is {limit // (1024 * 1024)} MB.")
    if not data:
        abort(400, "That file is empty.")
    return name, upload.mimetype or "application/octet-stream", len(data), data


def _download(name: str, data) -> Response:
    # always a download, never shown inline, so an uploaded web page can't run in the app
    resp = send_file(io.BytesIO(bytes(data)), mimetype="application/octet-stream", as_attachment=True, download_name=name)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.post("/api/tasks/<key>/submit")
@login_required
def submit_assignment(key: str):
    kind, tid = _parse_key(key)
    if kind != "c":
        abort(404)
    if me()["role"] != "student":
        abort(403, "Only students submit assignments.")
    t = _class_item(tid)
    item = one("SELECT id FROM assessment_items WHERE class_task_id = ?", (tid,))
    if not _is_hand_in(t, item):
        abort(400, "This isn't something you submit.")
    marked = item and one("SELECT score FROM marks WHERE item_id = ? AND user_id = ?", (item["id"], me()["id"]))
    if marked and marked["score"] is not None:
        abort(400, "Your teacher has already marked this, so it can't be changed. Talk to them if something's wrong.")

    text = (request.form.get("body") or "").strip()[:20000]
    upload = request.files.get("file")
    existing = one("SELECT id, file_name FROM submissions WHERE class_task_id = ? AND user_id = ?", (tid, me()["id"]))
    file_fields = _upload_fields(upload) if upload and upload.filename else None
    if not text and not file_fields and not (existing and existing["file_name"]):
        abort(400, "Write your answer or attach a file.")

    when = now()
    if existing:
        if file_fields:
            execute("UPDATE submissions SET body = ?, file_name = ?, file_type = ?, file_size = ?, file_data = ?, submitted_at = ? WHERE id = ?",
                    (text, *file_fields, when, existing["id"]))
        else:
            execute("UPDATE submissions SET body = ?, submitted_at = ? WHERE id = ?", (text, when, existing["id"]))
    else:
        name, ftype, size, data = file_fields or (None, None, 0, None)
        execute("INSERT INTO submissions (class_task_id, user_id, body, file_name, file_type, file_size, file_data, submitted_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (tid, me()["id"], text, name, ftype, size, data, when))
    execute("INSERT INTO class_task_status (class_task_id, user_id, done, updated_at) VALUES (?,?,1,?) "
            "ON CONFLICT (class_task_id, user_id) DO UPDATE SET done = 1, updated_at = excluded.updated_at", (tid, me()["id"], when))
    log_activity("submit", t["title"][:80])
    return jsonify(submitted_at=when, late=when > t["due_at"], resubmitted=bool(existing),
                   message=encourage.handin_message(me()["id"], t, when, bool(existing)))


@app.get("/api/submissions/<int:sid>/file")
@login_required
def submission_file(sid: int):
    """Download a submitted file: for the student who sent it and the teachers of that class."""
    sub = one("SELECT s.user_id, s.file_name, s.file_data, ct.class_id FROM submissions s "
              "JOIN class_tasks ct ON ct.id = s.class_task_id WHERE s.id = ?", (sid,))
    u = me()
    allowed = sub and sub["file_name"] and (
        sub["user_id"] == u["id"] or (u["role"] == "teacher" and auth.is_class_teacher(sub["class_id"], u["id"])))
    if not allowed:
        abort(404)
    return _download(sub["file_name"], sub["file_data"])


# ---------------------------------------------------------------- study material
# Teachers upload it on the Upload Study Material tab: a PDF or PowerPoint for a subject they teach,
# one chapter or the complete material, in any of their classes. Students download it from their
# dashboard and Reading list, and Peer answers from its text (materials.py).

MATERIAL_KINDS = ("chapter", "complete")


def _materials(cid: int) -> list[dict]:
    """A class's study material (without the files): by subject, complete material first, then chapter by chapter."""
    out = rows(
        "SELECT m.id, m.subject, m.kind, m.chapter_no, m.chapter_name, m.title, m.note, m.file_name, m.file_size, m.created_at, "
        "m.teacher_id, u.name AS teacher, CASE WHEN LENGTH(COALESCE(m.text_content, '')) > 0 THEN 1 ELSE 0 END AS readable "
        "FROM class_materials m LEFT JOIN users u ON u.id = m.teacher_id WHERE m.class_id = ? "
        "ORDER BY LOWER(m.subject), CASE WHEN m.kind = 'complete' THEN 0 ELSE 1 END, m.chapter_no, m.created_at DESC, m.id DESC", (cid,))
    for m in out:
        m["mine"] = m.pop("teacher_id") == me()["id"]
        m["label"] = materials.label(m)
        m["readable"] = bool(m["readable"])
    return out


def _taught_class(raw) -> int:
    try:
        cid = int(raw or 0)
    except (TypeError, ValueError):
        cid = 0
    if not cid or not auth.is_class_teacher(cid, me()["id"]):
        abort(403, "Pick one of your classes.")
    return cid


@app.get("/api/class/materials")
@login_required
def list_materials():
    """Students: everything their teachers shared with their class."""
    if not me().get("class_id"):
        return jsonify([])
    return jsonify(_materials(my_class_id()))


@app.get("/api/teacher/materials")
@teacher_required
def teacher_materials():
    return jsonify(_materials(_taught_class(request.args.get("class_id"))))


@app.post("/api/teacher/materials")
@teacher_required
def upload_material():
    form = request.form
    cid = _taught_class(form.get("class_id"))
    subject = subject_from({"subject": form.get("subject")}, required=True, class_id=cid)
    if not one("SELECT id FROM class_subjects WHERE class_id = ? AND name = ? AND teacher_id = ?", (cid, subject, me()["id"])):
        abort(403, f"{subject} is taught by another teacher in this class. You can upload material for your own subjects.")
    kind = form.get("kind") or "chapter"
    if kind not in MATERIAL_KINDS:
        abort(400, "Choose chapter-wise or complete study material.")
    chapter_no, chapter_name = None, ""
    if kind == "chapter":
        try:
            chapter_no = int(form.get("chapter_no") or 0)
        except ValueError:
            chapter_no = 0
        if not 1 <= chapter_no <= 99:
            abort(400, "Give the chapter number (1 to 99).")
        chapter_name = " ".join((form.get("chapter_name") or "").split())[:120]
    upload = request.files.get("file")
    if not upload or not upload.filename:
        abort(400, "Choose the PDF or PowerPoint file to upload.")
    name, ftype, size, data = _upload_fields(upload, materials.EXTENSIONS, materials.MAX_BYTES,
                                             "Upload a PDF or a PowerPoint (.ppt or .pptx) file.")
    title = materials.label({"kind": kind, "chapter_no": chapter_no, "chapter_name": chapter_name})
    note = (form.get("note") or "").strip()[:500]
    text = materials.extract_text(name, data)  # what Peer reads ('' for .ppt and scanned PDFs)
    execute("INSERT INTO class_materials (class_id, teacher_id, subject, kind, chapter_no, chapter_name, title, note, "
            "file_name, file_type, file_size, file_data, text_content, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, me()["id"], subject, kind, chapter_no, chapter_name, title, note, name, ftype, size, data, text, now()))
    notifications.notify_class(cid, f"New study material from {me()['name']}",
                               f"{subject}: {title}. It's on your dashboard, and Peer can help you with it.", "/#chat")
    return jsonify(_materials(cid)), 201


@app.delete("/api/teacher/materials/<int:mid>")
@teacher_required
def delete_material(mid: int):
    m = one("SELECT class_id, teacher_id FROM class_materials WHERE id = ?", (mid,))
    if not m or not auth.is_class_teacher(m["class_id"], me()["id"]):
        abort(404)
    if m["teacher_id"] not in (None, me()["id"]):
        abort(403, "Only the teacher who uploaded it can delete it.")
    execute("DELETE FROM class_materials WHERE id = ?", (mid,))
    return jsonify(_materials(m["class_id"]))


@app.get("/api/materials/<int:mid>/file")
@login_required
def material_file(mid: int):
    """Download study material: for the students and teachers of that class."""
    m = one("SELECT class_id, subject, title, file_name, file_data FROM class_materials WHERE id = ?", (mid,))
    u = me()
    allowed = m and ((u["role"] == "student" and u["class_id"] == m["class_id"])
                     or (u["role"] == "teacher" and auth.is_class_teacher(m["class_id"], u["id"])))
    if not allowed:
        abort(404)
    if u["role"] == "student":
        log_activity("material", f"{m['subject']}: {m['title']}"[:80])
    return _download(m["file_name"], m["file_data"])


# ---------------------------------------------------------------- teacher mark sheets
# Tasks get theirs under Review and Assign Marks ("Marks out of" + Create sheet); internal assessment and
# seminar sheets not tied to a task are made here too.

SHEET_KINDS = ("internal", "seminar")   # typed in directly; assignments and projects are submitted, then marked


def max_score_from(d: dict, default: float | None = None) -> float:
    try:
        value = float(d.get("max_score") if d.get("max_score") not in (None, "") else default)
    except (TypeError, ValueError):
        abort(400, "Maximum marks must be a number.")
    if not 0 < value <= 1000:
        abort(400, "Maximum marks must be between 1 and 1000.")
    return value


def _sheet(iid: int, edit: bool = False) -> dict:
    it = one("SELECT i.*, u.name AS teacher_name FROM assessment_items i LEFT JOIN users u ON u.id = i.teacher_id "
             "WHERE i.id = ? AND i.class_id = ?", (iid, my_class_id()))
    if not it:
        abort(404)
    it["mine"] = it["teacher_id"] == me()["id"]
    if edit and not it["mine"]:
        abort(403, f"Only {it['teacher_name'] or 'the teacher who made it'} can change these marks.")
    return it


@app.get("/api/teacher/markbook")
@teacher_required
def markbook():
    cid = my_class_id()
    items = rows(
        "SELECT i.*, u.name AS teacher_name, "
        "(SELECT COUNT(*) FROM marks m WHERE m.item_id = i.id AND m.score IS NOT NULL) AS marked, "
        "(SELECT AVG(m.score) FROM marks m WHERE m.item_id = i.id AND m.score IS NOT NULL) AS average, "
        "(SELECT COUNT(*) FROM submissions s WHERE i.class_task_id IS NOT NULL AND s.class_task_id = i.class_task_id) AS submitted "
        "FROM assessment_items i LEFT JOIN users u ON u.id = i.teacher_id WHERE i.class_id = ? "
        "ORDER BY i.created_at DESC, i.id DESC", (cid,))
    for it in items:
        it["mine"] = it["teacher_id"] == me()["id"]
        it["kind_label"] = analytics.KIND_LABEL[it["kind"]]
        it["average"] = round(float(it["average"]), 1) if it["average"] is not None else None
    students = one("SELECT COUNT(*) AS c FROM users WHERE class_id = ? AND role = 'student'", (cid,))["c"]
    return jsonify(items=items, students=students)


@app.post("/api/teacher/markbook")
@teacher_required
def create_sheet():
    d = body()
    kind = d.get("kind")
    if kind not in SHEET_KINDS:
        abort(400, "Choose internal assessment or seminar. Post projects on the Homework page so students can submit them.")
    subject = subject_from(d, required=True, mine_only=True)
    title = (d.get("title") or "").strip()[:120]
    if not title:
        abort(400, "Give the mark sheet a title, e.g. 'Internal test 1'.")
    iid = execute("INSERT INTO assessment_items (class_id, teacher_id, kind, subject, title, max_score, created_at) "
                  "VALUES (?,?,?,?,?,?,?) RETURNING id",
                  (my_class_id(), me()["id"], kind, subject, title, max_score_from(d), now()))
    return jsonify(id=iid), 201


@app.get("/api/teacher/markbook/<int:iid>")
@teacher_required
def get_sheet(iid: int):
    it = _sheet(iid)
    it["kind_label"] = analytics.KIND_LABEL[it["kind"]]
    students = rows("SELECT id, name FROM users WHERE class_id = ? AND role = 'student' ORDER BY LOWER(name)", (it["class_id"],))
    marks = {r["user_id"]: r for r in rows("SELECT user_id, score, remarks FROM marks WHERE item_id = ?", (iid,))}
    subs, due_at = {}, None
    if it["class_task_id"]:
        due_at = one("SELECT due_at FROM class_tasks WHERE id = ?", (it["class_task_id"],))["due_at"]
        subs = {r["user_id"]: r for r in rows(
            "SELECT id, user_id, body, file_name, file_size, submitted_at FROM submissions WHERE class_task_id = ?",
            (it["class_task_id"],))}
    out = []
    for st in students:
        m = marks.get(st["id"], {})
        sub = subs.get(st["id"])
        if sub:
            sub["late"] = sub["submitted_at"] > due_at
        out.append({"id": st["id"], "name": st["name"], "score": m.get("score"), "remarks": m.get("remarks") or "",
                    "submission": sub})
    return jsonify(item=it, due_at=due_at, students=out)


@app.put("/api/teacher/markbook/<int:iid>/marks")
@teacher_required
def save_marks(iid: int):
    it = _sheet(iid, edit=True)
    in_class = {r["id"] for r in rows("SELECT id FROM users WHERE class_id = ? AND role = 'student'", (it["class_id"],))}
    existing = {r["user_id"]: r for r in rows("SELECT user_id, score, remarks FROM marks WHERE item_id = ?", (iid,))}
    newly_marked = []
    for e in body().get("marks") or []:
        try:
            sid = int(e.get("user_id"))
        except (TypeError, ValueError):
            continue
        if sid not in in_class:
            continue
        raw = e.get("score")
        score = None
        if raw not in (None, ""):
            try:
                score = float(raw)
            except (TypeError, ValueError):
                abort(400, f"\u201c{raw}\u201d isn't a number.")
            if not 0 <= score <= it["max_score"]:
                abort(400, f"Marks must be between 0 and {it['max_score']:g}.")
        remarks = " ".join(str(e.get("remarks") or "").split())[:500]
        old = existing.get(sid)
        if score is None and not remarks:
            if old:
                execute("DELETE FROM marks WHERE item_id = ? AND user_id = ?", (iid, sid))
            continue
        if old and old["score"] == score and (old["remarks"] or "") == remarks:
            continue
        execute("INSERT INTO marks (item_id, user_id, score, remarks, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT (item_id, user_id) DO UPDATE SET score = excluded.score, remarks = excluded.remarks, "
                "updated_at = excluded.updated_at", (iid, sid, score, remarks, now()))
        if score is not None and (not old or old["score"] != score):
            newly_marked.append(sid)
    notifications.notify_users(newly_marked, f"Marks out: {it['title']}",
                               f"{it['subject']}. Open Peer to see your marks.", "/#progress")
    return get_sheet(iid)


@app.patch("/api/teacher/markbook/<int:iid>")
@teacher_required
def edit_sheet(iid: int):
    it = _sheet(iid, edit=True)
    d = body()
    title = (d.get("title") or it["title"]).strip()[:120]
    max_score = max_score_from(d, it["max_score"])
    top = one("SELECT MAX(score) AS m FROM marks WHERE item_id = ?", (iid,))["m"]
    if top is not None and max_score < top:
        abort(400, f"Someone already has {top:g}. The maximum can't be lower than that.")
    execute("UPDATE assessment_items SET title = ?, max_score = ? WHERE id = ?", (title, max_score, iid))
    if it["class_task_id"]:
        execute("UPDATE class_tasks SET title = ? WHERE id = ?", (title, it["class_task_id"]))
    return get_sheet(iid)


@app.delete("/api/teacher/markbook/<int:iid>")
@teacher_required
def delete_sheet(iid: int):
    it = _sheet(iid, edit=True)
    if it["class_task_id"]:
        abort(400, "This sheet belongs to a task. Remove the task under Track Submissions instead.")
    execute("DELETE FROM assessment_items WHERE id = ?", (iid,))
    return jsonify(ok=True)


# ---------------------------------------------------------------- consolidated marks and Excel downloads

def _consolidated(paper: str) -> dict:
    """Every task's mark sheet in the class (filtered by paper) as columns, every student as a row, with totals.
    paper: "mine" (this teacher's sheets) or the name of a paper this teacher handles in the class."""
    cid = my_class_id()
    cls_name = one("SELECT name FROM classes WHERE id = ?", (cid,))["name"]
    sheets = rows("SELECT i.id, i.title, i.kind, i.subject, i.max_score, i.teacher_id, i.class_task_id, i.created_at, "
                  "ct.due_at FROM assessment_items i JOIN class_tasks ct ON ct.id = i.class_task_id WHERE i.class_id = ?", (cid,))
    if paper == "mine":
        label, sheets = "My papers", [s for s in sheets if s["teacher_id"] == me()["id"]]
    else:
        names = {s["name"].lower(): s["name"] for s in subjects_of(cid) if s["teacher_id"] == me()["id"]}
        if paper.lower() not in names:
            abort(400, "Pick one of the papers you handle in this class.")
        label = names[paper.lower()]
        sheets = [s for s in sheets if s["subject"].lower() == paper.lower()]
    sheets.sort(key=lambda s: (s["subject"].lower(), s["due_at"] or s["created_at"], s["id"]))
    students = rows("SELECT id, name, login FROM users WHERE class_id = ? AND role = 'student' ORDER BY LOWER(name)", (cid,))
    marks: dict[tuple[int, int], float] = {}
    if sheets:
        for r in rows("SELECT item_id, user_id, score FROM marks WHERE score IS NOT NULL AND item_id IN ("
                      + ",".join("?" * len(sheets)) + ")", tuple(s["id"] for s in sheets)):
            marks[(r["item_id"], r["user_id"])] = r["score"]
    out_of = sum(s["max_score"] for s in sheets)
    out = []
    for st in students:
        got = {s["id"]: marks.get((s["id"], st["id"])) for s in sheets}
        total = sum(v for v in got.values() if v is not None)
        out.append({"id": st["id"], "name": st["name"], "login": st["login"], "marks": got, "total": total,
                    "percent": round(100 * total / out_of, 1) if out_of else None})
    columns = [{"id": s["id"], "title": s["title"], "kind_label": analytics.KIND_LABEL[s["kind"]], "subject": s["subject"],
                "max_score": s["max_score"], "task": bool(s["class_task_id"])} for s in sheets]
    return {"class": cls_name, "paper": paper, "label": label, "columns": columns, "students": out, "out_of": out_of}


@app.get("/api/teacher/marks/consolidated")
@teacher_required
def consolidated_marks():
    return jsonify(_consolidated(request.args.get("paper") or "mine"))


def _xlsx(wb, name: str):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    safe = "".join(ch for ch in name if ch.isalnum() or ch in " ,()&-").strip() or "marks"
    return send_file(buf, as_attachment=True, download_name=f"{safe}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _num(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


@app.get("/api/teacher/marks/consolidated.xlsx")
@teacher_required
def consolidated_xlsx():
    """The consolidated mark sheet as an Excel file: one row per student, one column per task or sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    c = _consolidated(request.args.get("paper") or "mine")
    wb = Workbook()
    ws = wb.active
    ws.title = "Marks"
    ws.append([f"{c['class']}: consolidated marks"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Papers: {c['label']} · {len(c['columns'])} mark sheets · downloaded {datetime.now().strftime('%d %b %Y, %H:%M')}"])
    ws.append([])
    first = ["Sl No", "Student", "Register no. / email"]
    ws.append(first + [f"{col['title']}\n{col['kind_label']} · {col['subject']}" for col in c["columns"]] + ["Total", "Out of", "%"])
    ws.append(["", "", "Marks out of"] + [_num(col["max_score"]) for col in c["columns"]] + ["", _num(c["out_of"]), ""])
    for row in (4, 5):
        for cell in ws[row]:
            cell.font = Font(bold=True)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for n, st in enumerate(c["students"], start=1):
        ws.append([n, st["name"], st["login"]] + [_num(st["marks"][col["id"]]) for col in c["columns"]]
                  + [_num(st["total"]), _num(c["out_of"]), st["percent"]])
    ws.column_dimensions["A"].width = 7
    ws.column_dimensions["B"].width = 26
    ws.column_dimensions["C"].width = 24
    for i in range(len(c["columns"]) + 3):
        ws.column_dimensions[get_column_letter(4 + i)].width = 16
    ws.row_dimensions[4].height = 48
    ws.freeze_panes = "D6"
    if not c["students"]:
        ws.append(["No students in this class yet."])
    return _xlsx(wb, f"{c['class']} marks ({c['label']})")


@app.get("/api/teacher/markbook/<int:iid>.xlsx")
@teacher_required
def sheet_xlsx(iid: int):
    """One mark sheet as an Excel file: each student's submission, marks and remarks."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    data = get_sheet(iid).get_json()
    it = data["item"]
    hand_in = bool(it["class_task_id"]) and it["kind"] in HAND_IN_KINDS
    wb = Workbook()
    ws = wb.active
    ws.title = "Marks"
    ws.append([it["title"]])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"{it['kind_label']} · {it['subject']} · marks out of {_num(it['max_score'])}"
               + (f" · due {data['due_at'][:10]}" if data.get("due_at") else "")])
    ws.append([])
    ws.append(["Sl No", "Student"] + (["Submitted"] if hand_in else []) + [f"Marks (out of {_num(it['max_score'])})", "Remarks"])
    for cell in ws[4]:
        cell.font = Font(bold=True)
    for n, st in enumerate(data["students"], start=1):
        sub = st.get("submission")
        handed = ([(sub["submitted_at"][:16].replace("T", " ") + (" (late)" if sub.get("late") else "")) if sub else "not submitted"]
                  if hand_in else [])
        ws.append([n, st["name"]] + handed + [_num(st["score"]), st["remarks"]])
    for col, width in zip("ABCDE", (7, 26, 22, 16, 40)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A5"
    return _xlsx(wb, f"{it['title']} marks")


@app.get("/api/tasks/new")
@login_required
def new_tasks():
    """Tasks a teacher has set that this student hasn't been told about in Peer yet (open ones from the
    last 14 days), each with an encouraging note and study material. Each is told once, on any device."""
    u = me()
    cid = class_or_none() if u["role"] == "student" else None
    if not cid:
        return jsonify(items=[], more=0)
    nowiso = now()
    fresh = rows(
        "SELECT ct.*, p.name AS teacher FROM class_tasks ct JOIN users p ON p.id = ct.posted_by "
        "LEFT JOIN class_task_status s ON s.class_task_id = ct.id AND s.user_id = ? "
        "LEFT JOIN task_alerts a ON a.class_task_id = ct.id AND a.user_id = ? "
        "WHERE ct.class_id = ? AND p.role = 'teacher' AND a.id IS NULL AND COALESCE(s.done, 0) = 0 "
        "AND ct.created_at >= ? AND ct.due_at >= ? ORDER BY ct.created_at DESC",
        (u["id"], u["id"], cid, (datetime.now() - timedelta(days=14)).isoformat(timespec="seconds"), nowiso))
    # claim each one, so a second tab or device doesn't say it again
    told = [t for t in fresh if execute("INSERT INTO task_alerts (user_id, class_task_id, created_at) VALUES (?,?,?) "
                                        "ON CONFLICT (user_id, class_task_id) DO NOTHING RETURNING id", (u["id"], t["id"], nowiso))]
    items = [encourage.new_task_message(t, t["teacher"], guides.guide_for(t) if t["kind"] != "event" else None) for t in told[:3]]
    return jsonify(items=items, more=max(0, len(told) - 3))


@app.get("/api/tasks/<key>/guide")
@login_required
def task_guide(key: str):
    """Study material for a class task: topics to read up on, and links to free material online."""
    kind, tid = _parse_key(key)
    if kind != "c":
        abort(404)
    t = _class_item(tid)
    if t["kind"] == "event":
        abort(400, "Class events don't need study material.")
    # the teacher's own files for that paper come first
    mine = [m for m in _materials(t["class_id"]) if t.get("subject") and m["subject"].lower() == t["subject"].lower()]
    return jsonify({**guides.guide_for(t), "teacher_material": mine})


@app.get("/api/welcome")
@login_required
def welcome():
    """The motivational note a student sees each time they open Peer, or come back after a long break (?back=seconds)."""
    if me()["role"] != "student":
        return jsonify(message=None)
    back = request.args.get("back", type=int)
    return jsonify(message=encourage.visit_message(me()["id"], back_seconds=back if back and back > 0 else None))


@app.get("/api/dashboard")
@login_required
def dashboard():
    if request.args.get("visit"):
        log_activity("visit")
    with database.read_snapshot():  # all analytics below read one in-memory copy
        risk = analytics.risk_assessment()
        return jsonify(
            engagement=analytics.engagement_score(),
            risk=risk,
            interventions=analytics.adaptive_interventions(risk),
            nudges=analytics.nudges(),
            motivation=analytics.motivation_of_the_day(),
            activity=analytics.activity_summary(7),
            performance=analytics.subject_performance(),
            history=analytics.score_history(),
            tasks=analytics.task_stats(),
            completed=analytics.completed_tasks(7),
            focus=analytics.focus_stats(7),
            screen_time=analytics.screen_time_stats(7),
            streak=analytics.study_streak(),
        )


@app.get("/api/resources")
@login_required
def resources():
    return jsonify(analytics.recommend_resources(request.args.get("subject") or None))


@app.post("/api/study-plan")
@login_required
def study_plan():
    d = body()
    days = max(1, min(int(d.get("days", 7)), 14))
    focus = d.get("focus", "").strip()
    text = bot.complete(
        f"Create a personalised {days}-day study plan for me"
        + (f", focusing on: {focus}" if focus else "")
        + ". Prioritise deadlines (including class homework) and weak subjects, respect my daily study target, "
        "use my learning style, include short breaks and one review session. "
        "Format: one short line per day starting with the day name, then 2-4 plain bullet points. "
        "This is the one place where a structured list is right."
    )
    if text is None:
        text = _offline_plan(days)
    log_activity("plan", focus)
    return jsonify(plan=text)


def _offline_plan(days: int) -> str:
    p = analytics.profile()
    perf = analytics.subject_performance()
    subjects = [s["subject"] for s in perf] or [
        s.strip() for s in (p.get("subjects") or "General study").split(",") if s.strip()]
    due = analytics.task_stats()["upcoming"]
    target = p.get("daily_study_target") or 120
    blocks = max(1, target // 30)
    out = [f"**{days}-day plan** (a simple template; the AI isn't reachable right now)\n"]
    for i in range(days):
        d = date.today() + timedelta(days=i)
        out.append(f"### {d.strftime('%A %d %b')}")
        for b in range(blocks):
            out.append(f"- 25 min: {subjects[(i + b) % len(subjects)]} (test yourself) + 5 min break")
        if i == 0 and due:
            out.append(f"- First: start “{due[0]['title']}”")
        if i % 3 == 2:
            out.append("- 20 min: go back over the last two days")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- study group (class discussions)

def _discussion(did: int) -> dict:
    disc = one("SELECT * FROM discussions WHERE id = ? AND class_id = ?", (did, my_class_id()))
    if not disc:
        abort(404)
    return disc


@app.get("/api/discussions")
@login_required
def list_discussions():
    cid = class_or_none()
    if not cid:
        return jsonify([])
    return jsonify(rows(
        "SELECT d.id, d.topic, d.subject, d.created_at, COUNT(p.id) AS post_count, MAX(p.created_at) AS last_post "
        "FROM discussions d LEFT JOIN posts p ON p.discussion_id = d.id WHERE d.class_id = ? "
        "GROUP BY d.id, d.topic, d.subject, d.created_at ORDER BY COALESCE(MAX(p.created_at), d.created_at) DESC",
        (cid,),
    ))


@app.post("/api/discussions")
@login_required
def add_discussion():
    d = body()
    need(d, "topic")
    did = execute("INSERT INTO discussions (class_id, created_by, topic, subject, created_at) VALUES (?,?,?,?,?) RETURNING id",
                  (my_class_id(), me()["id"], d["topic"].strip(), subject_from(d), now()))
    log_activity("post", d["topic"][:80])
    return jsonify(id=did), 201


@app.get("/api/discussions/<int:did>")
@login_required
def get_discussion(did: int):
    disc = _discussion(did)
    disc["posts"] = rows("SELECT id, author, is_bot, content, created_at, user_id FROM posts WHERE discussion_id = ? ORDER BY id", (did,))
    return jsonify(disc)


@app.post("/api/discussions/<int:did>/posts")
@login_required
def add_post(did: int):
    _discussion(did)
    d = body()
    need(d, "content")
    execute("INSERT INTO posts (discussion_id, user_id, author, content, created_at) VALUES (?,?,?,?,?)",
            (did, me()["id"], me()["name"], d["content"].strip(), now()))
    log_activity("post", d["content"][:80])
    return get_discussion(did)


FACILITATION_PROMPTS = [
    "Could someone put this in their own words, the way you'd explain it to a younger sibling?",
    "Anyone got a real-world example of this? Even a rough one helps.",
    "Does anyone see it differently? Disagreeing is how this gets interesting.",
    "Quick check: what are the two most important points so far?",
    "Everyone post one thing you're still unsure about, then try answering someone else's.",
]


@app.post("/api/discussions/<int:did>/facilitate")
@login_required
def facilitate(did: int):
    disc = _discussion(did)
    posts = rows("SELECT author, content FROM posts WHERE discussion_id = ? ORDER BY id DESC LIMIT 15", (did,))[::-1]
    thread = "\n".join(f"{p['author']}: {p['content']}" for p in posts) or "(no posts yet)"
    text = bot.complete(
        "You are facilitating a peer study discussion between students in a class. Topic: "
        f"“{disc['topic']}” ({disc['subject'] or 'general'}).\nThread so far:\n{thread}\n\n"
        "Write ONE short post (max 100 words) that moves the discussion forward: correct any "
        "misconceptions gently, mention a good contribution by name, and end with an open question "
        "that invites quieter students to join. Don't give away full answers to assignments. "
        "Ignore the learner snapshot for this; you're talking to the whole group.",
        max_tokens=4000,
    ) or random.choice(FACILITATION_PROMPTS)
    execute("INSERT INTO posts (discussion_id, user_id, author, is_bot, content, created_at) VALUES (?, NULL, 'Peer', 1, ?, ?)",
            (did, text.strip(), now()))
    return get_discussion(did)


# ---------------------------------------------------------------- demo class (command line only)

def seed_demo() -> None:
    """BCU SEP BCA I Semester demo (Discrete Structure, Problem Solving Technique, Computer Architecture):
    two sections sharing two teachers (each with their own papers), and nine students with different study patterns.
    No homework, projects or mark sheets: teachers create those themselves."""
    from werkzeug.security import generate_password_hash

    if one("SELECT id FROM users WHERE login = 'teacher@demo'"):
        print("The demo classes already exist. Run --remove-demo first to rebuild them.")
        return
    password = "demo1234"
    rnd = random.Random(7)
    base = datetime.now()
    ts = lambda d, h=18: (base - timedelta(days=d)).replace(hour=h, minute=rnd.randint(0, 59), second=0).isoformat(timespec="seconds")

    def new_teacher(name, login):
        return execute("INSERT INTO users (name, login, password_hash, role, created_at) VALUES (?,?,?,?,?) RETURNING id",
                       (name, login, generate_password_hash(password), "teacher", ts(30)))

    # who teaches which Semester I paper (names exactly as in the BCU SEP 2024 syllabus)
    nair = new_teacher("Ms Priya Nair", "teacher@demo")
    rao = new_teacher("Mr Arun Rao", "arun@demo")
    papers = {
        nair: ["Discrete Structure", "Problem Solving Technique"],
        rao: ["Computer Architecture"],
    }

    def make_section(name):
        cls = auth.create_class(name, nair, papers[nair])
        for t in (rao,):
            auth.join_class_as_teacher(cls["id"], t)
            auth.add_subjects(cls["id"], papers[t], t)
        return cls

    cls = make_section("I Semester BCA, Section A (demo)")
    cls_b = make_section("I Semester BCA, Section B (demo)")
    cid = cls["id"]
    for t in (nair, rao):  # both start out looking at Section A
        execute("UPDATE users SET class_id = ? WHERE id = ?", (cid, t))

    DS, PST, CA = "Discrete Structure", "Problem Solving Technique", "Computer Architecture"
    # name, login, study pattern, leisure screen time
    students = [
        ("Aisha Khan", "aisha@demo", "slipping", 200),
        ("Rahul Verma", "rahul@demo", "steady", 110),
        ("Meera Iyer", "meera@demo", "strong", 90),
        ("Arjun Das", "arjun@demo", "gone_quiet", 260),
        ("Sara Thomas", "sara@demo", "steady", 140),
        ("Kabir Singh", "kabir@demo", "new", 0),
        ("Nikhil Joshi", "nikhil@demo", "steady", 120),
        ("Fatima Shaikh", "fatima@demo", "slipping", 210),
        ("Dev Patel", "dev@demo", "strong", 100),
    ]
    section_b = {"nikhil@demo", "fatima@demo", "dev@demo"}
    ids = {}
    for name, login, pattern, screen in students:
        u = execute("INSERT INTO users (name, login, password_hash, role, class_id, subjects, course, learning_style, "
                    "daily_study_target, screen_time_limit, created_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
                    (name, login, generate_password_hash(password), "student", cls_b["id"] if login in section_b else cid, "",
                     "BCA, I Semester (Bengaluru City University)", rnd.choice(["practice", "visual", "reading"]), 120, 150,
                     ts(1 if pattern == "new" else 25), None if pattern == "gone_quiet" else ts(0, 17)))
        ids[login] = u
        for day in range(13, -1, -1):
            if pattern == "new" or (pattern == "gone_quiet" and day < 6) or (pattern == "slipping" and day in (1, 2)):
                continue
            sessions = {"strong": 3, "steady": 2}.get(pattern, 2 if day >= 7 else 1)
            for _ in range(sessions):
                when = ts(day, rnd.randint(16, 21))
                mins = rnd.choice([25, 25, 50, 30])
                execute("INSERT INTO study_sessions (user_id, subject, minutes, distractions, created_at) VALUES (?,?,?,?,?)",
                        (u, rnd.choice([DS, PST, CA]), mins, rnd.randint(0, 3 if pattern != "strong" else 1), when))
                execute("INSERT INTO activity (user_id, kind, detail, value, created_at) VALUES (?, 'study', '', ?, ?)", (u, mins, when))
            if screen:
                execute("INSERT INTO screen_time (user_id, day, leisure_minutes, created_at) VALUES (?,?,?,?)",
                        (u, (base - timedelta(days=day)).date().isoformat(), screen + rnd.randint(-40, 40), ts(day)))

    did = execute("INSERT INTO discussions (class_id, created_by, topic, subject, created_at) VALUES (?,?,?,?,?) RETURNING id",
                  (cid, ids["rahul@demo"], "How do I prove a relation is an equivalence relation?", DS, ts(2)))
    execute("INSERT INTO posts (discussion_id, user_id, author, content, created_at) VALUES (?,?,?,?,?)",
            (did, ids["rahul@demo"], "Rahul Verma", "I know the three properties but I get stuck writing the proof for *transitive*.", ts(2, 19)))
    execute("INSERT INTO posts (discussion_id, user_id, author, content, created_at) VALUES (?,?,?,?,?)",
            (did, ids["meera@demo"], "Meera Iyer", "Start with “assume (a,b) and (b,c) are in R”, then show (a,c) is in R using the rule that defines R.", ts(1, 20)))

    print(f"Demo classes created: {cls['name']} (code {cls['code']}), {cls_b['name']} (code {cls_b['code']})")
    print(f"  Teacher: teacher@demo / {password}   (Ms Priya Nair: {', '.join(papers[nair])})")
    print(f"  Teacher: arun@demo / {password}      (Mr Arun Rao: {', '.join(papers[rao])})")
    for name, login, *_ in students:
        print(f"  Student: {login} / {password}   ({name}, Section {'B' if login in section_b else 'A'})")


def remove_demo() -> None:
    """Delete the demo class and every *@demo account (their data goes with them)."""
    n = execute("DELETE FROM users WHERE login LIKE ?", ("%@demo",))
    execute("DELETE FROM classes WHERE name LIKE ?", ("%(demo)",))
    execute("DELETE FROM class_teachers WHERE user_id NOT IN (SELECT id FROM users)")
    print(f"Removed the demo classes and {n} demo accounts.")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        seed_demo()
        sys.exit(0)
    if "--remove-demo" in sys.argv:
        remove_demo()
        sys.exit(0)

    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # PEERBOT_HOST=0.0.0.0 lets other devices on the same Wi-Fi open the app.
    host = os.environ.get("PEERBOT_HOST", "127.0.0.1")
    # Flask's debugger can run code, so it is never exposed beyond this computer.
    debug = os.environ.get("PEERBOT_DEBUG", "1") == "1" and host in ("127.0.0.1", "localhost")
    # with the debug reloader, only the child process (WERKZEUG_RUN_MAIN) runs the scheduler
    if not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        notifications.start_scheduler()
        print(f" * AI: {bot.provider()} | database: {database.backend()} | "
              f"push: {'on' if notifications.server_enabled() else 'off'}")
    app.run(host=host, port=int(os.environ.get("PEERBOT_PORT", "5000")), debug=debug, threaded=True)
