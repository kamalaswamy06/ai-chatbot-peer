"""AI-based Virtual Peer Bot - web server (multi-user: one class, a teacher and students).

Run:            python app.py          then open http://127.0.0.1:5000
Demo class:     python app.py --demo   (creates a sample class with a teacher and students)
"""
from __future__ import annotations

import os
import random
import secrets
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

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


load_env_file()

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, session, stream_with_context

import analytics
import auth
import bot
import database
import notifications
from auth import current_user, login_required, teacher_required
from database import execute, init_db, log_activity, now, one, rows

app = Flask(__name__)
app.config.update(
    SECRET_KEY=ensure_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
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
auth.ensure_teacher_codes()
if RENAMED:
    print(f" * Upgraded to multi-user. Old single-student tables kept as: {', '.join('v1_' + t for t in RENAMED)}")


# ---------------------------------------------------------------- request setup

@app.before_request
def _load_user():
    g.user = None
    if request.endpoint in ("static", "firebase_sw"):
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


def subjects_of(class_id: int) -> list[dict]:
    return rows(
        "SELECT s.id, s.name, s.teacher_id, u.name AS teacher_name FROM class_subjects s "
        "LEFT JOIN users u ON u.id = s.teacher_id WHERE s.class_id = ? ORDER BY LOWER(s.name)", (class_id,))


def subject_from(d: dict, required: bool = False, mine_only: bool = False) -> str:
    """The subject in a request, checked against the class's list (or, for teachers posting, the
    subjects they teach there). Returns the class's spelling."""
    value = " ".join(str(d.get("subject") or "").split())
    if not value:
        if required:
            abort(400, "Pick a subject.")
        return ""
    for s in subjects_of(my_class_id()):
        if s["name"].lower() == value.lower():
            if mine_only and s["teacher_id"] != me()["id"]:
                abort(403, f"{s['name']} is taught by {s['teacher_name'] or 'another teacher'} in this class. "
                           "You can post homework for your own subjects.")
            return s["name"]
    abort(400, f"“{value}” isn't one of your class's subjects. Pick one from the list.")


for code in (400, 403, 404, 429):
    app.register_error_handler(code, lambda e, code=code: (jsonify(error=e.description), code))


# ---------------------------------------------------------------- pages

@app.get("/")
def index():
    if not current_user():
        return redirect("/login")
    return render_template("index.html")


@app.get("/login")
def login_page():
    if current_user():
        return redirect("/")
    return render_template("login.html")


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
        }
        if teacher:  # join codes are only ever shown to teachers
            c = one("SELECT code, teacher_code FROM classes WHERE id = ?", (cid,))
            cls.update(code=c["code"], teacher_code=c["teacher_code"])
    out = {"user": auth.public_user(u), "cls": cls}
    if teacher:
        out["classes"] = rows(
            "SELECT c.id, c.name, (SELECT COUNT(*) FROM users s WHERE s.class_id = c.id AND s.role = 'student') AS students "
            "FROM class_teachers t JOIN classes c ON c.id = t.class_id WHERE t.user_id = ? ORDER BY LOWER(c.name)", (u["id"],))
    return jsonify(out)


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
    names = auth.clean_subjects(body().get("names") or body().get("name") or "")
    if not names:
        abort(400, "Type a subject name.")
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


# ---------------------------------------------------------------- a teacher's classes

@app.post("/api/teacher/classes")
@teacher_required
def create_another_class():
    d = body()
    name = (d.get("name") or "").strip()
    if not name:
        abort(400, "Give the class a name.")
    cls = auth.create_class(name, me()["id"], auth.clean_subjects(d.get("subjects") or ""))
    return jsonify(id=cls["id"], code=cls["code"]), 201


@app.post("/api/teacher/classes/join")
@teacher_required
def join_colleagues_class():
    code = (body().get("teacher_code") or "").strip().upper()
    cls = one("SELECT id, name FROM classes WHERE teacher_code = ?", (code,))
    if not cls:
        abort(400, "That teacher code doesn't match any class. Check it with your colleague.")
    if auth.is_class_teacher(cls["id"], me()["id"]):
        abort(400, f"You already teach {cls['name']}.")
    auth.join_class_as_teacher(cls["id"], me()["id"])
    return jsonify(id=cls["id"], name=cls["name"])


@app.post("/api/teacher/classes/<int:cid>/switch")
@teacher_required
def switch_class(cid: int):
    if not auth.is_class_teacher(cid, me()["id"]):
        abort(403, "You don't teach that class.")
    execute("UPDATE users SET class_id = ? WHERE id = ?", (cid, me()["id"]))
    return jsonify(ok=True)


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
        abort(400, "Push isn't set up on the server yet (FIREBASE_SERVICE_ACCOUNT in .env).")
    sent = notifications.send([me()["id"]], "Testing, testing", "If you can read this, reminders will reach you.", "/")
    if not sent:
        abort(400, notifications.status()["last_error"] or "No device got it. Turn on notifications first.")
    return jsonify(sent=sent)


# ---------------------------------------------------------------- profile

PROFILE_FIELDS = ("name", "course", "goals", "learning_style", "daily_study_target", "screen_time_limit")  # subjects come from the class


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
    cid = me().get("class_id")
    if not cid:
        return tasks
    prog = analytics.class_progress(cid)
    for t in tasks:
        if t["source"] == "class":
            t["class_done"] = prog["done"].get(t["id"], 0)
            t["class_size"] = prog["students"]
    return tasks


@app.get("/api/tasks")
@login_required
def list_tasks():
    return jsonify(_with_progress(analytics.my_tasks()))


def _post_class_item(d: dict, kind_default: str) -> int:
    u = me()
    cid = my_class_id()
    need(d, "title", "due_at")
    title = d["title"].strip()
    tid = execute(
        "INSERT INTO class_tasks (class_id, posted_by, title, kind, subject, details, due_at, created_at) "
        "VALUES (?,?,?,?,?,?,?,?) RETURNING id",
        (cid, u["id"], title, d.get("kind") or kind_default, subject_from(d, mine_only=u["role"] == "teacher"),
         (d.get("details") or "").strip(), d["due_at"], now()),
    )
    due = datetime.fromisoformat(d["due_at"])
    when = due.strftime("%A %d %b, %H:%M")
    if u["role"] == "teacher":
        notifications.notify_class(cid, f"New: {title}", f"From {u['name']}. Due {when}.", "/#planner")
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
        title = (one("SELECT title FROM tasks WHERE id = ?", (tid,)) or {}).get("title", "")
    else:
        title = _class_item(tid)["title"]
        execute(
            "INSERT INTO class_task_status (class_task_id, user_id, done, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT (class_task_id, user_id) DO UPDATE SET done = excluded.done, updated_at = excluded.updated_at",
            (tid, me()["id"], done, now()),
        )
    if done:
        log_activity("task_done", title)
    return jsonify(ok=True)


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
    cid = my_class_id()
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
    for t in items:
        finished = done.get(t["id"], set())
        t["done_names"] = [s["name"] for s in students if s["id"] in finished]
        t["pending_names"] = [s["name"] for s in students if s["id"] not in finished]
        t["mine"] = t["posted_by"] == me()["id"]
        t["can_remove"] = t["mine"] or t["posted_by_role"] in (None, "student")
    return jsonify(items=items, students=len(students))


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


@app.post("/api/screen-time")
@login_required
def add_screen_time():
    d = body()
    minutes = int(d.get("minutes", -1))
    if not 0 <= minutes <= 1440:
        abort(400, "minutes required")
    day = d.get("day") or (date.today() - timedelta(days=1)).isoformat()
    execute(
        "INSERT INTO screen_time (user_id, day, leisure_minutes, created_at) VALUES (?,?,?,?) "
        "ON CONFLICT (user_id, day) DO UPDATE SET leisure_minutes = excluded.leisure_minutes",
        (me()["id"], day, minutes, now()),
    )
    log_activity("screen_time", day, minutes)
    return jsonify(analytics.screen_time_stats())


# ---------------------------------------------------------------- progress

@app.get("/api/assessments")
@login_required
def list_assessments():
    return jsonify(rows("SELECT * FROM assessments WHERE user_id = ? ORDER BY taken_at DESC", (me()["id"],)))


@app.post("/api/assessments")
@login_required
def add_assessment():
    d = body()
    need(d, "score")
    subject = subject_from(d, required=True)
    score, max_score = float(d["score"]), float(d.get("max_score") or 100)
    if max_score <= 0 or score < 0 or score > max_score:
        abort(400, "The mark has to be between 0 and the maximum.")
    execute("INSERT INTO assessments (user_id, subject, title, score, max_score, taken_at) VALUES (?,?,?,?,?,?)",
            (me()["id"], subject, d.get("title", "").strip(), score, max_score, d.get("taken_at") or now()))
    log_activity("assessment", subject, 100 * score / max_score)
    return jsonify(ok=True), 201


@app.delete("/api/assessments/<int:aid>")
@login_required
def delete_assessment(aid: int):
    execute("DELETE FROM assessments WHERE id = ? AND user_id = ?", (aid, me()["id"]))
    return jsonify(ok=True)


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
    return jsonify(rows(
        "SELECT d.id, d.topic, d.subject, d.created_at, COUNT(p.id) AS post_count, MAX(p.created_at) AS last_post "
        "FROM discussions d LEFT JOIN posts p ON p.discussion_id = d.id WHERE d.class_id = ? "
        "GROUP BY d.id, d.topic, d.subject, d.created_at ORDER BY COALESCE(MAX(p.created_at), d.created_at) DESC",
        (my_class_id(),),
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
    """Two demo classes sharing two teachers (each with their own subjects), and nine students
    with different study patterns."""
    from werkzeug.security import generate_password_hash

    if one("SELECT id FROM users WHERE login = 'teacher@demo'"):
        print("The demo class already exists.")
        return
    password = "demo1234"
    rnd = random.Random(7)
    base = datetime.now()
    ts = lambda d, h=18: (base - timedelta(days=d)).replace(hour=h, minute=rnd.randint(0, 59), second=0).isoformat(timespec="seconds")

    teacher = execute("INSERT INTO users (name, login, password_hash, role, created_at) VALUES (?,?,?,?,?) RETURNING id",
                      ("Ms Priya Nair", "teacher@demo", generate_password_hash(password), "teacher", ts(30)))
    physics_teacher = execute("INSERT INTO users (name, login, password_hash, role, created_at) VALUES (?,?,?,?,?) RETURNING id",
                              ("Mr Arun Rao", "physics@demo", generate_password_hash(password), "teacher", ts(30)))
    cls = auth.create_class("CS Year 1, Section A (demo)", teacher, ["Mathematics", "Programming"])
    cid = cls["id"]
    auth.join_class_as_teacher(cid, physics_teacher)
    auth.add_subjects(cid, ["Physics", "English"], physics_teacher)
    cls_b = auth.create_class("CS Year 1, Section B (demo)", teacher, ["Mathematics"])
    auth.join_class_as_teacher(cls_b["id"], physics_teacher)
    auth.add_subjects(cls_b["id"], ["Physics"], physics_teacher)
    for t in (teacher, physics_teacher):  # both start out looking at Section A
        execute("UPDATE users SET class_id = ? WHERE id = ?", (cid, t))
    poster = {"Mathematics": teacher, "Programming": teacher, "Physics": physics_teacher, "English": physics_teacher}

    # name, login, (study days pattern, minutes), marks per subject, screen time
    students = [
        ("Aisha Khan", "aisha@demo", "slipping", {"Mathematics": [70, 61, 52, 44], "Physics": [68, 70, 74, 77]}, 200),
        ("Rahul Verma", "rahul@demo", "steady", {"Mathematics": [78, 81, 84, 86], "Physics": [72, 75, 74, 79]}, 110),
        ("Meera Iyer", "meera@demo", "strong", {"Mathematics": [88, 91, 90, 94], "Physics": [85, 87, 92, 90]}, 90),
        ("Arjun Das", "arjun@demo", "gone_quiet", {"Mathematics": [60, 55, 48, 41], "Physics": [58, 52, 50, 45]}, 260),
        ("Sara Thomas", "sara@demo", "steady", {"Mathematics": [65, 70, 72, 75], "Physics": [62, 66, 70, 71]}, 140),
        ("Kabir Singh", "kabir@demo", "new", {}, 0),
        ("Nikhil Joshi", "nikhil@demo", "steady", {"Mathematics": [74, 77, 80, 82], "Physics": [70, 73, 71, 76]}, 120),
        ("Fatima Shaikh", "fatima@demo", "slipping", {"Mathematics": [66, 60, 55, 49], "Physics": [72, 68, 63, 58]}, 210),
        ("Dev Patel", "dev@demo", "strong", {"Mathematics": [84, 88, 87, 91], "Physics": [80, 83, 86, 88]}, 100),
    ]
    section_b = {"nikhil@demo", "fatima@demo", "dev@demo"}
    ids = {}
    for name, login, pattern, marks, screen in students:
        u = execute("INSERT INTO users (name, login, password_hash, role, class_id, subjects, learning_style, "
                    "daily_study_target, screen_time_limit, created_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
                    (name, login, generate_password_hash(password), "student", cls_b["id"] if login in section_b else cid, "",
                     rnd.choice(["practice", "visual", "reading"]), 120, 150,
                     ts(1 if pattern == "new" else 25), None if pattern == "gone_quiet" else ts(0, 17)))
        ids[login] = u
        for subj, scores in marks.items():
            for i, s in enumerate(scores):
                execute("INSERT INTO assessments (user_id, subject, title, score, max_score, taken_at) VALUES (?,?,?,?,?,?)",
                        (u, subj, f"Quiz {i + 1}", s, 100, ts(26 - i * 7, 10)))
        for day in range(13, -1, -1):
            if pattern == "new" or (pattern == "gone_quiet" and day < 6) or (pattern == "slipping" and day in (1, 2)):
                continue
            sessions = {"strong": 3, "steady": 2}.get(pattern, 2 if day >= 7 else 1)
            for _ in range(sessions):
                when = ts(day, rnd.randint(16, 21))
                mins = rnd.choice([25, 25, 50, 30])
                execute("INSERT INTO study_sessions (user_id, subject, minutes, distractions, created_at) VALUES (?,?,?,?,?)",
                        (u, rnd.choice(list(marks) or ["Mathematics"]), mins, rnd.randint(0, 3 if pattern != "strong" else 1), when))
                execute("INSERT INTO activity (user_id, kind, detail, value, created_at) VALUES (?, 'study', '', ?, ?)", (u, mins, when))
            if screen:
                execute("INSERT INTO screen_time (user_id, day, leisure_minutes, created_at) VALUES (?,?,?,?)",
                        (u, (base - timedelta(days=day)).date().isoformat(), screen + rnd.randint(-40, 40), ts(day)))

    homework = [
        ("Calculus problem set 4", "assignment", "Mathematics", 1, "Questions 1-12 from chapter 4. Show your working."),
        ("Physics lab report: pendulum", "assignment", "Physics", 3, "Use the data from Tuesday's lab. Max 4 pages."),
        ("Mid-term: Mathematics", "exam", "Mathematics", 6, "Chapters 1-5. Calculators allowed."),
        ("Reading: Newton's laws summary", "assignment", "Physics", -1, "One page in your own words."),
    ]
    hw_ids = []
    for title, kind, subj, days, details in homework:
        due = (base + timedelta(days=days)).replace(hour=17, minute=0, second=0).isoformat(timespec="seconds")
        hw_ids.append(execute("INSERT INTO class_tasks (class_id, posted_by, title, kind, subject, details, due_at, created_at) "
                              "VALUES (?,?,?,?,?,?,?,?) RETURNING id", (cid, poster[subj], title, kind, subj, details, due, ts(5, 9))))
    for title, kind, subj, days, details in [
        ("Algebra worksheet 2", "assignment", "Mathematics", 2, "Both sides of the sheet."),
        ("Optics lab write-up", "assignment", "Physics", 4, "Ray diagrams for all three set-ups."),
    ]:
        due = (base + timedelta(days=days)).replace(hour=17, minute=0, second=0).isoformat(timespec="seconds")
        execute("INSERT INTO class_tasks (class_id, posted_by, title, kind, subject, details, due_at, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (cls_b["id"], poster[subj], title, kind, subj, details, due, ts(4, 9)))
    # who has finished what
    for login, done in {"rahul@demo": [0, 3], "meera@demo": [0, 1, 3], "sara@demo": [3], "aisha@demo": []}.items():
        for i in done:
            execute("INSERT INTO class_task_status (class_task_id, user_id, done, updated_at) VALUES (?,?,1,?)",
                    (hw_ids[i], ids[login], ts(1)))
    # a student-shared revision session
    due = (base + timedelta(days=4)).replace(hour=16, minute=0, second=0).isoformat(timespec="seconds")
    execute("INSERT INTO class_tasks (class_id, posted_by, title, kind, subject, details, due_at, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (cid, ids["meera@demo"], "Group revision for the maths mid-term", "event", "Mathematics",
             "Library, room 2. Bring past papers.", due, ts(1)))

    did = execute("INSERT INTO discussions (class_id, created_by, topic, subject, created_at) VALUES (?,?,?,?,?) RETURNING id",
                  (cid, ids["rahul@demo"], "Why does the derivative of x² equal 2x?", "Mathematics", ts(2)))
    execute("INSERT INTO posts (discussion_id, user_id, author, content, created_at) VALUES (?,?,?,?,?)",
            (did, ids["rahul@demo"], "Rahul Verma", "I memorised the power rule but I don't get *why* it works.", ts(2, 19)))
    execute("INSERT INTO posts (discussion_id, user_id, author, content, created_at) VALUES (?,?,?,?,?)",
            (did, ids["meera@demo"], "Meera Iyer", "Try ((x+h)² − x²)/h and let h go to 0. The 2x falls out.", ts(1, 20)))

    print(f"Demo classes created: {cls['name']} (code {cls['code']}), {cls_b['name']} (code {cls_b['code']})")
    print(f"  Teacher: teacher@demo / {password}   (Ms Priya Nair: Mathematics, Programming)")
    print(f"  Teacher: physics@demo / {password}   (Mr Arun Rao: Physics, English)")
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
