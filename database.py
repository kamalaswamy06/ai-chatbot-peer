"""Storage for the virtual peer bot (multi-user: classes, teachers, students).

Backends:
- Supabase (PostgreSQL) when SUPABASE_DB_URL is set - the hosted research database.
- SQLite file `peerbot.db` otherwise - zero-setup local fallback.

Queries are written once with `?` placeholders in SQL that both engines accept;
this module adapts them for PostgreSQL. Timestamps are stored as ISO-8601 text
so the same comparisons and substr() date grouping work on both.

Every per-learner table carries user_id. The signed-in user for the current
request (or scheduler step) lives in a context variable - see as_user()/uid().
"""
from __future__ import annotations

import contextvars
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).with_name("peerbot.db")

# Tables of the first, single-student version. They are renamed to v1_<name> (kept, not deleted).
V1_TABLES = (
    "profile", "messages", "activity", "tasks", "study_sessions", "assessments",
    "screen_time", "discussions", "posts", "push_tokens", "notifications_sent",
)

TABLES = (
    "classes", "class_teachers", "class_subjects", "users", "messages", "activity", "tasks", "class_tasks", "class_task_status",
    "assessment_items", "marks", "submissions",
    "study_sessions", "assessments", "screen_time", "discussions", "posts", "push_tokens",
    "notifications_sent", "ext_devices", "site_time", "screen_nudges", "away_time", "away_open", "task_guides",
    "task_alerts", "class_materials",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS classes (
    id {pk},
    name TEXT NOT NULL,
    code TEXT NOT NULL UNIQUE,              -- students join with this
    teacher_code TEXT,                      -- other teachers join with this (never shown to students)
    teacher_id BIGINT,                      -- the teacher who created the class
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS class_subjects (         -- the class's subject list, managed by the teacher
    id {pk},
    class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    teacher_id BIGINT,                      -- who teaches this subject in this class
    created_at TEXT NOT NULL,
    UNIQUE (class_id, name)
);
CREATE TABLE IF NOT EXISTS users (
    id {pk},
    name TEXT NOT NULL,
    login TEXT NOT NULL UNIQUE,             -- email or student ID, stored lower-case
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('student','teacher')),
    class_id BIGINT REFERENCES classes(id) ON DELETE SET NULL,  -- students: their class; teachers: the class they're viewing
    course TEXT DEFAULT '',
    subjects TEXT DEFAULT '',
    goals TEXT DEFAULT '',
    learning_style TEXT DEFAULT 'mixed',
    daily_study_target INTEGER DEFAULT 120,
    screen_time_limit INTEGER DEFAULT 180,
    created_at TEXT NOT NULL,
    last_seen_at TEXT,
    must_change_password INTEGER NOT NULL DEFAULT 0   -- set for accounts a teacher created (imported)
);
CREATE TABLE IF NOT EXISTS class_teachers (         -- a class can have several teachers; a teacher several classes
    id {pk},
    class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    UNIQUE (class_id, user_id)
);
CREATE TABLE IF NOT EXISTS messages (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    detail TEXT DEFAULT '',
    value {real} DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (                  -- a student's private to-dos
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'assignment',
    subject TEXT DEFAULT '',
    due_at TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS class_tasks (            -- homework/exams posted by the teacher, or shared by a student
    id {pk},
    class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    posted_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'assignment',
    subject TEXT DEFAULT '',
    details TEXT DEFAULT '',
    due_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS class_task_status (      -- each student's own tick on a class item
    id {pk},
    class_task_id BIGINT NOT NULL REFERENCES class_tasks(id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    done INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE (class_task_id, user_id)
);
CREATE TABLE IF NOT EXISTS assessment_items (       -- a mark sheet: one assignment, internal test, seminar or project
    id {pk},
    class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    teacher_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
    class_task_id BIGINT REFERENCES class_tasks(id) ON DELETE CASCADE,  -- set for assignments
    kind TEXT NOT NULL CHECK (kind IN ('assignment', 'internal', 'seminar', 'project')),
    subject TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    max_score {real} NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS marks (                  -- one student's marks on one mark sheet, entered by the teacher
    id {pk},
    item_id BIGINT NOT NULL REFERENCES assessment_items(id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    score {real},
    remarks TEXT DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE (item_id, user_id)
);
CREATE TABLE IF NOT EXISTS submissions (            -- a student's work for an assignment
    id {pk},
    class_task_id BIGINT NOT NULL REFERENCES class_tasks(id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT DEFAULT '',
    file_name TEXT,
    file_type TEXT,
    file_size INTEGER NOT NULL DEFAULT 0,
    file_data {blob},
    submitted_at TEXT NOT NULL,
    UNIQUE (class_task_id, user_id)
);
CREATE TABLE IF NOT EXISTS study_sessions (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject TEXT DEFAULT '',
    minutes INTEGER NOT NULL,
    distractions INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assessments (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject TEXT NOT NULL,
    title TEXT DEFAULT '',
    score {real} NOT NULL,
    max_score {real} NOT NULL DEFAULT 100,
    taken_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS screen_time (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    leisure_minutes INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, day)
);
CREATE TABLE IF NOT EXISTS discussions (
    id {pk},
    class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    created_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
    topic TEXT NOT NULL,
    subject TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS posts (
    id {pk},
    discussion_id BIGINT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
    user_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
    author TEXT NOT NULL,
    is_bot INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS push_tokens (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications_sent (
    id {pk},
    key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
-- browsers a student linked with the Peer Focus extension (screentime.py)
CREATE TABLE IF NOT EXISTS ext_devices (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label TEXT DEFAULT '',
    link_code TEXT,                    -- one-time code shown on the Focus page, until used
    link_expires TEXT,
    token_hash TEXT UNIQUE,            -- sha256 of the extension's token; NULL once unlinked
    created_at TEXT NOT NULL,
    last_seen_at TEXT
);
-- seconds a student spent on each listed site per day, as counted by one linked browser
CREATE TABLE IF NOT EXISTS site_time (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id BIGINT NOT NULL,
    day TEXT NOT NULL,
    site TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (device_id, day, site)
);
-- each time a student left Peer (another tab, site or app) while it was open, and for how long
CREATE TABLE IF NOT EXISTS away_time (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    started_at TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    during_focus INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
-- a student who left Peer on a phone and isn't back yet. A phone pauses Peer's page while another app is in
-- front, so the page can't remind them itself: the server sends the reminders to this device by push.
CREATE TABLE IF NOT EXISTS away_open (
    id {pk},
    user_id BIGINT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    token TEXT NOT NULL,                    -- the phone's push token
    started_at TEXT NOT NULL,
    during_focus INTEGER NOT NULL DEFAULT 0,
    focus_left INTEGER,                     -- seconds left on the focus timer as they left
    sent INTEGER NOT NULL DEFAULT 0,        -- how many of the reminders have gone out
    next_at BIGINT NOT NULL DEFAULT 0,      -- when the next one is due, in Unix seconds (the Supabase job reads it)
    created_at TEXT NOT NULL
);
-- the supportive nudges sent about screen time: threshold > 0 time totals, 0 opening a site, -1 away from Peer
CREATE TABLE IF NOT EXISTS screen_nudges (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    threshold INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    url TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
-- study material for a teacher's task: the topics the AI picked (JSON), made once and shared by the class
CREATE TABLE IF NOT EXISTS task_guides (
    id {pk},
    class_task_id BIGINT NOT NULL UNIQUE REFERENCES class_tasks(id) ON DELETE CASCADE,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
-- which new tasks each student has been told about in Peer (the "New task from..." note)
CREATE TABLE IF NOT EXISTS task_alerts (
    id {pk},
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    class_task_id BIGINT NOT NULL REFERENCES class_tasks(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, class_task_id)
);
-- study material a teacher shares with a class (Upload Study Material): a PDF or PowerPoint, one chapter
-- or the complete material of a subject. Students download it (dashboard, Reading list), and Peer answers
-- from its text. The file is kept in the database, like submissions.
CREATE TABLE IF NOT EXISTS class_materials (
    id {pk},
    class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    teacher_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
    subject TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'complete',  -- chapter | complete
    chapter_no INTEGER,
    chapter_name TEXT DEFAULT '',
    title TEXT NOT NULL,
    note TEXT DEFAULT '',
    file_name TEXT NOT NULL,
    file_type TEXT,
    file_size INTEGER NOT NULL DEFAULT 0,
    file_data {blob} NOT NULL,
    text_content TEXT DEFAULT '',            -- the file's text, for Peer
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_materials_class ON class_materials (class_id);
CREATE INDEX IF NOT EXISTS ix_users_class ON users (class_id);
CREATE INDEX IF NOT EXISTS ix_subjects_class ON class_subjects (class_id);
CREATE INDEX IF NOT EXISTS ix_class_teachers_user ON class_teachers (user_id);
CREATE INDEX IF NOT EXISTS ix_messages_user ON messages (user_id);
CREATE INDEX IF NOT EXISTS ix_activity_user ON activity (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_tasks_user ON tasks (user_id);
CREATE INDEX IF NOT EXISTS ix_class_tasks_class ON class_tasks (class_id, due_at);
CREATE INDEX IF NOT EXISTS ix_cts_user ON class_task_status (user_id);
CREATE INDEX IF NOT EXISTS ix_site_time_user ON site_time (user_id, day);
CREATE INDEX IF NOT EXISTS ix_away_time_user ON away_time (user_id, day);
CREATE INDEX IF NOT EXISTS ix_screen_nudges_user ON screen_nudges (user_id, day);
CREATE INDEX IF NOT EXISTS ix_ext_devices_user ON ext_devices (user_id);
CREATE INDEX IF NOT EXISTS ix_items_class ON assessment_items (class_id);
CREATE INDEX IF NOT EXISTS ix_items_task ON assessment_items (class_task_id);
CREATE INDEX IF NOT EXISTS ix_marks_user ON marks (user_id);
CREATE INDEX IF NOT EXISTS ix_submissions_task ON submissions (class_task_id);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON study_sessions (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_assess_user ON assessments (user_id);
CREATE INDEX IF NOT EXISTS ix_discussions_class ON discussions (class_id);
CREATE INDEX IF NOT EXISTS ix_posts_discussion ON posts (discussion_id);
CREATE INDEX IF NOT EXISTS ix_push_user ON push_tokens (user_id)
"""


def _resolve_pg_url() -> str:
    """SUPABASE_DB_URL, with [YOUR-PASSWORD] filled from SUPABASE_DB_PASSWORD if present."""
    from urllib.parse import quote

    url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if "[YOUR-PASSWORD]" in url:
        password = os.environ.get("SUPABASE_DB_PASSWORD", "").strip()
        if not password:
            return ""  # not configured yet -> local SQLite
        url = url.replace("[YOUR-PASSWORD]", quote(password, safe=""))
    return url


PG_URL = _resolve_pg_url()
_pool = None


def backend() -> str:
    return "supabase" if PG_URL else "sqlite"


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- current user

_current_user: contextvars.ContextVar[int | None] = contextvars.ContextVar("current_user", default=None)


def uid() -> int:
    u = _current_user.get()
    if u is None:
        raise RuntimeError("no signed-in user in this context")
    return u


def set_user(user_id: int | None):
    return _current_user.set(user_id)


@contextmanager
def as_user(user_id: int):
    """Run analytics for a given learner (scheduler, teacher roster)."""
    token = _current_user.set(user_id)
    try:
        yield
    finally:
        _current_user.reset(token)


# ---------------------------------------------------------------- connections

def _get_pool():
    global _pool
    if _pool is None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        _pool = ConnectionPool(
            PG_URL,
            min_size=1,
            max_size=5,
            # prepare_threshold=None: Supabase's pooler (port 6543) can't use prepared statements.
            # autocommit: one network round trip per statement instead of BEGIN/query/COMMIT.
            kwargs={"row_factory": dict_row, "prepare_threshold": None, "autocommit": True},
            open=True,
        )
    return _pool


def _pg_sql(sql: str, params) -> tuple[str, tuple | None]:
    if not params:
        return sql, None
    return sql.replace("%", "%%").replace("?", "%s"), tuple(params)


@contextmanager
def connect():
    """Yields a `run(sql, params)` function."""
    if PG_URL:
        with _get_pool().connection() as conn:
            def run(sql, params=()):
                return conn.execute(*_pg_sql(sql, params))
            yield run
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield lambda sql, params=(): conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()


def check_connection() -> None:
    """Fail fast with Postgres's own message (e.g. wrong password) instead of a pool timeout."""
    if PG_URL:
        import psycopg

        psycopg.connect(PG_URL, connect_timeout=15, prepare_threshold=None).close()


def _existing_tables(run) -> set[str]:
    if PG_URL:
        return {r["tablename"] for r in run("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()}
    return {r[0] for r in run("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}


def _retire_v1_tables(run) -> list[str]:
    """The single-student version had a `profile` table. Rename its tables to v1_* (kept as a backup)."""
    existing = _existing_tables(run)
    if "profile" not in existing:
        return []
    renamed = []
    for t in V1_TABLES:
        if t in existing and f"v1_{t}" not in existing:
            run(f"ALTER TABLE {t} RENAME TO v1_{t}")
            renamed.append(t)
    return renamed


def _columns(run, table: str) -> set[str]:
    if PG_URL:
        return {r["column_name"] for r in run(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?", (table,)).fetchall()}
    return {r[1] for r in run(f"PRAGMA table_info({table})").fetchall()}


def _upgrade(run) -> None:
    """Bring older multi-user databases up to date (one teacher per class -> many). Safe to run every start."""
    if "teacher_code" not in _columns(run, "classes"):
        run("ALTER TABLE classes ADD COLUMN teacher_code TEXT")
    if "teacher_id" not in _columns(run, "class_subjects"):
        run("ALTER TABLE class_subjects ADD COLUMN teacher_id BIGINT")
    for short, full in (("I BCA", "I Semester BCA"), ("II BCA", "II Semester BCA"), ("III BCA", "III Semester BCA")):
        run("UPDATE classes SET name = ? WHERE name = ?", (full, short))
    if "must_change_password" not in _columns(run, "users"):
        run("ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0")
    have = _columns(run, "class_materials")  # chapter-wise or complete, and the text Peer reads
    for col, ddl in (("kind", "kind TEXT NOT NULL DEFAULT 'complete'"), ("chapter_no", "chapter_no INTEGER"),
                     ("chapter_name", "chapter_name TEXT DEFAULT ''"), ("text_content", "text_content TEXT DEFAULT ''")):
        if col not in have:
            run(f"ALTER TABLE class_materials ADD COLUMN {ddl}")
    # the class creator teaches there, and teaches the subjects added before subjects had teachers
    run("INSERT INTO class_teachers (class_id, user_id, created_at) "
        "SELECT c.id, c.teacher_id, c.created_at FROM classes c WHERE c.teacher_id IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM users u WHERE u.id = c.teacher_id) "
        "AND NOT EXISTS (SELECT 1 FROM class_teachers t WHERE t.class_id = c.id AND t.user_id = c.teacher_id)")
    run("UPDATE class_subjects SET teacher_id = (SELECT c.teacher_id FROM classes c WHERE c.id = class_subjects.class_id) "
        "WHERE teacher_id IS NULL")


def init_db() -> list[str]:
    """Create tables. Returns the names of any old tables that were renamed to v1_*."""
    if PG_URL:
        check_connection()
        ddl = SCHEMA.format(pk="BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", real="DOUBLE PRECISION", blob="BYTEA")
        # drop "-- comments" first: they may contain ";" and statements are split on ";"
        ddl = "\n".join(line.split("--", 1)[0] for line in ddl.splitlines())
        # Row Level Security with no policies: Supabase's public REST API (anon key) can't read
        # student data. This server connects as the table owner, which RLS doesn't restrict.
        ddl += ";" + ";".join(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY" for t in TABLES)
        with connect() as run:
            renamed = _retire_v1_tables(run)
            for stmt in filter(str.strip, ddl.split(";")):
                run(stmt)
            _upgrade(run)
        return renamed
    conn = sqlite3.connect(DB_PATH)
    try:
        renamed = _retire_v1_tables(lambda sql, params=(): conn.execute(sql, params))
        conn.executescript(SCHEMA.format(pk="INTEGER PRIMARY KEY AUTOINCREMENT", real="REAL", blob="BLOB"))
        _upgrade(lambda sql, params=(): conn.execute(sql, params))
        conn.commit()
    finally:
        conn.close()
    return renamed


# ---------------------------------------------------------------- per-request read cache
# A page asks the same questions several times. With a remote database every repeat costs
# a network round trip, so identical reads within one request are answered once.

_cache: contextvars.ContextVar[dict | None] = contextvars.ContextVar("query_cache", default=None)


def begin_request_cache() -> None:
    _cache.set({})


def end_request_cache() -> None:
    _cache.set(None)


# ---------------------------------------------------------------- read snapshot
# Analytics run dozens of small queries. Against a distant Supabase server each costs a round
# trip, so for analytics we fetch the relevant learners' rows in ONE query and answer the
# queries from an in-memory SQLite copy. Writes always go to the real database.

SNAPSHOT_TABLES = ("users", "activity", "tasks", "class_tasks", "class_task_status", "assessment_items", "marks",
                   "study_sessions", "assessments", "screen_time", "site_time", "away_time")
_USER_COLUMNS = ("id, name, login, role, class_id, course, subjects, goals, learning_style, "
                 "daily_study_target, screen_time_limit, created_at, last_seen_at")
_snapshot: contextvars.ContextVar[sqlite3.Connection | None] = contextvars.ContextVar("snapshot", default=None)


@contextmanager
def read_snapshot(user_ids: list[int] | None = None, class_id: int | None = None):
    """Serve reads of SNAPSHOT_TABLES for these learners (default: current user) from memory."""
    if not PG_URL or _snapshot.get() is not None:  # local DB is already fast / already inside one
        yield
        return
    ids = list(user_ids) if user_ids else [uid()]
    if class_id is None:
        with connect() as run:
            r = run("SELECT class_id FROM users WHERE id = ?", (ids[0],)).fetchone()
        class_id = r["class_id"] if r else None
    cid = class_id or -1
    parts = {
        # all class members (names for "posted by"), never password hashes
        "users": f"SELECT {_USER_COLUMNS} FROM users t WHERE t.class_id = ? OR t.id = ANY(?)",
        "activity": "SELECT * FROM activity t WHERE t.user_id = ANY(?)",
        "tasks": "SELECT * FROM tasks t WHERE t.user_id = ANY(?)",
        "class_tasks": "SELECT * FROM class_tasks t WHERE t.class_id = ?",
        "class_task_status": "SELECT t.* FROM class_task_status t JOIN class_tasks c ON c.id = t.class_task_id WHERE c.class_id = ?",
        "assessment_items": "SELECT * FROM assessment_items t WHERE t.class_id = ?",
        "marks": "SELECT * FROM marks t WHERE t.user_id = ANY(?)",
        "study_sessions": "SELECT * FROM study_sessions t WHERE t.user_id = ANY(?)",
        "assessments": "SELECT * FROM assessments t WHERE t.user_id = ANY(?)",
        "screen_time": "SELECT * FROM screen_time t WHERE t.user_id = ANY(?)",
        "site_time": "SELECT * FROM site_time t WHERE t.user_id = ANY(?)",
        "away_time": "SELECT * FROM away_time t WHERE t.user_id = ANY(?)",
    }
    args = {"users": (cid, ids), "class_tasks": (cid,), "class_task_status": (cid,), "assessment_items": (cid,)}
    select, params = [], []
    for table, sub in parts.items():
        select.append(f"(SELECT COALESCE(json_agg(t), '[]'::json) FROM ({sub}) t) AS {table}")
        params.extend(args.get(table, (ids,)))
    with connect() as run:
        data = run("SELECT " + ", ".join(select), params).fetchone()

    mem = sqlite3.connect(":memory:", check_same_thread=False)
    mem.row_factory = sqlite3.Row
    mem.executescript(SCHEMA.format(pk="INTEGER PRIMARY KEY", real="REAL", blob="BLOB").replace("NOT NULL REFERENCES", "REFERENCES"))
    mem.execute("PRAGMA foreign_keys = OFF")
    for table in SNAPSHOT_TABLES:
        for r in data[table]:
            if table == "users":
                r = {**r, "password_hash": ""}
            mem.execute(f"INSERT INTO {table} ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", tuple(r.values()))
    token = _snapshot.set(mem)
    try:
        yield
    finally:
        _snapshot.reset(token)
        mem.close()


def _tables_in(sql: str) -> set[str]:
    words = set(sql.lower().replace(",", " ").replace("(", " ").replace(")", " ").split())
    return words & set(TABLES)


def _snapshot_covers(sql: str) -> bool:
    used = _tables_in(sql)
    return bool(used) and used <= set(SNAPSHOT_TABLES) and "password_hash" not in sql.lower()


# ---------------------------------------------------------------- query helpers

def rows(sql: str, params=()) -> list[dict]:
    mem = _snapshot.get()
    if mem is not None and _snapshot_covers(sql):
        return [dict(r) for r in mem.execute(sql, params).fetchall()]
    cache = _cache.get()
    key = (sql, tuple(params))
    if cache is not None and key in cache:
        return [dict(r) for r in cache[key]]  # copies: callers may modify results
    with connect() as run:
        result = [dict(r) for r in run(sql, params).fetchall()]
    if cache is not None:
        cache[key] = result
    return [dict(r) for r in result]


def one(sql: str, params=()) -> dict | None:
    result = rows(sql, params)
    return result[0] if result else None


def execute(sql: str, params=()):
    """Run a write. With `RETURNING id` returns the new id (or None if nothing was inserted)."""
    cache = _cache.get()
    if cache is not None:
        cache.clear()
    if _snapshot.get() is not None and _snapshot_covers(sql):
        _snapshot.set(None)  # snapshot is now stale: later reads in this block go to the database
    with connect() as run:
        cur = run(sql, params)
        if "RETURNING" in sql.upper():
            r = cur.fetchone()
            return (r["id"] if PG_URL else r[0]) if r else None
        return cur.rowcount


def log_activity(kind: str, detail: str = "", value: float = 0, user_id: int | None = None) -> None:
    execute(
        "INSERT INTO activity (user_id, kind, detail, value, created_at) VALUES (?,?,?,?,?)",
        (user_id or uid(), kind, detail, value, now()),
    )
