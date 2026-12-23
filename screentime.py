"""Screen time captured by the Peer Focus browser extension, and the supportive nudges it triggers.

The extension (extension/) counts time only on the sites in extension/sites.json: social media,
video and games. Linking: the student asks for a one-time code on the Focus page and types it into
the extension, which swaps it for a long-lived token (only its sha256 is stored). The extension
then sends each day's totals per site; Peer stores them per browser and answers with a nudge when
the day's total passes the next threshold.

Privacy: which sites a student used is shown only to that student. Teachers see screen time only
through the existing risk signal ("High leisure screen time"), as a number of days over the limit.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import analytics
from database import as_user, execute, now, one, rows

EXTENSION_DIR = Path(__file__).with_name("extension")
_SITES = json.loads((EXTENSION_DIR / "sites.json").read_text(encoding="utf8"))
SITES = {s["domain"]: s for s in _SITES["sites"]}
CATEGORIES = _SITES["categories"]

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_MINUTES = 10
FIRST_NUDGES = (20, 45, 75)     # minutes on these sites in a day; after the last, every REPEAT_EVERY more
REPEAT_EVERY = 30
COOLDOWN_MINUTES = 15           # never two nudges closer together than this


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- linking a browser

def new_link_code(user_id: int) -> dict:
    """A one-time code (10 minutes) for the student to type into the extension. Replaces any unused one."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    expires = (datetime.now() + timedelta(minutes=CODE_MINUTES)).isoformat(timespec="seconds")
    execute("DELETE FROM ext_devices WHERE user_id = ? AND token_hash IS NULL AND link_code IS NOT NULL", (user_id,))
    execute("INSERT INTO ext_devices (user_id, link_code, link_expires, created_at) VALUES (?,?,?,?)",
            (user_id, code, expires, now()))
    return {"code": f"{code[:4]}-{code[4:]}", "expires_at": expires, "minutes": CODE_MINUTES}


def link(code: str, label: str) -> dict | None:
    """Swap a link code for a token. Returns {token, name} or None if the code is wrong or old."""
    code = "".join(ch for ch in str(code or "").upper() if ch.isalnum())
    if len(code) != 8:
        return None
    d = one("SELECT d.id, d.user_id, d.link_expires, u.name, u.role FROM ext_devices d JOIN users u ON u.id = d.user_id "
            "WHERE d.link_code = ? AND d.token_hash IS NULL", (code,))
    if not d or d["link_expires"] < datetime.now().isoformat(timespec="seconds") or d["role"] != "student":
        return None
    token = secrets.token_urlsafe(32)
    execute("UPDATE ext_devices SET token_hash = ?, link_code = NULL, link_expires = NULL, label = ?, last_seen_at = ? "
            "WHERE id = ?", (_hash(token), str(label or "Browser")[:40], now(), d["id"]))
    return {"token": token, "name": d["name"]}


def device_for(token: str) -> dict | None:
    if not token:
        return None
    return one("SELECT id, user_id FROM ext_devices WHERE token_hash = ?", (_hash(token),))


def unlink(device_id: int) -> None:
    """The browser stops being able to send. Time it already sent stays in the student's history."""
    execute("UPDATE ext_devices SET token_hash = NULL, link_code = NULL WHERE id = ?", (device_id,))


def devices(user_id: int) -> list[dict]:
    return rows("SELECT id, label, created_at, last_seen_at FROM ext_devices WHERE user_id = ? AND token_hash IS NOT NULL "
                "ORDER BY id", (user_id,))


# ---------------------------------------------------------------- recording time

def valid_day(day: str) -> bool:
    try:
        d = date.fromisoformat(str(day))
    except ValueError:
        return False
    return date.today() - timedelta(days=2) <= d <= date.today() + timedelta(days=1)


def record(device: dict, day: str, sites: list) -> None:
    """Store the browser's running totals for `day` (absolute seconds per site, so a resend is harmless).
    Sites that aren't on the list are ignored."""
    totals: dict[str, int] = {}
    for s in sites or []:
        if not isinstance(s, dict):
            continue
        site = str(s.get("site", "")).lower()
        try:
            seconds = int(float(s.get("seconds") or 0))
        except (TypeError, ValueError):
            continue
        if site in SITES:
            totals[site] = max(0, min(seconds, 86400))
    stamp = now()
    if totals:
        execute("INSERT INTO site_time (user_id, device_id, day, site, seconds, updated_at) VALUES "
                + ",".join(["(?,?,?,?,?,?)"] * len(totals))
                + " ON CONFLICT (device_id, day, site) DO UPDATE SET seconds = excluded.seconds, updated_at = excluded.updated_at",
                tuple(v for site, sec in totals.items() for v in (device["user_id"], device["id"], day, site, sec, stamp)))
    execute("UPDATE ext_devices SET last_seen_at = ? WHERE id = ?", (stamp, device["id"]))


def by_site(user_id: int, day: str) -> list[dict]:
    """Today's minutes per site (all linked browsers added up), most first."""
    seconds: dict[str, int] = {}
    for r in rows("SELECT site, SUM(seconds) AS s FROM site_time WHERE user_id = ? AND day = ? GROUP BY site", (user_id, day)):
        seconds[r["site"]] = int(r["s"])
    merged: dict[str, dict] = {}  # x.com and twitter.com are one "X (Twitter)"
    for site, sec in seconds.items():
        info = SITES.get(site, {"label": site, "category": "social"})
        m = merged.setdefault(info["label"], {"label": info["label"], "category": CATEGORIES.get(info["category"], ""), "seconds": 0})
        m["seconds"] += sec
    out = [{**m, "minutes": round(m["seconds"] / 60)} for m in merged.values()]
    return sorted(out, key=lambda m: -m["seconds"])


def minutes_on(user_id: int, day: str) -> int:
    r = one("SELECT COALESCE(SUM(seconds), 0) AS s FROM site_time WHERE user_id = ? AND day = ?", (user_id, day))
    return round(int(r["s"]) / 60)


# ---------------------------------------------------------------- nudges

def _thresholds_up_to(total: int) -> list[int]:
    out = [t for t in FIRST_NUDGES if t <= total]
    t = FIRST_NUDGES[-1] + REPEAT_EVERY
    while t <= total:
        out.append(t)
        t += REPEAT_EVERY
    return out


def _duration(m: int) -> str:
    if m < 60:
        return f"{m} minutes"
    h, rest = divmod(m, 60)
    return f"{h} hour{'s' if h > 1 else ''}" + (f" {rest} minutes" if rest else "")


def _when(iso: str) -> str:
    due = datetime.fromisoformat(iso)
    days = (due.date() - date.today()).days
    clock = due.strftime("%I:%M %p").lstrip("0").replace(":00", "").lower()
    if days < -1:
        return f"{-days} days ago"
    if days == -1:
        return "yesterday"
    if days == 0:
        return f"today at {clock}" if due > datetime.now() else f"earlier today at {clock}"
    if days == 1:
        return "tomorrow"
    if days < 7:
        return f"on {due.strftime('%A')}"
    return f"on {due.strftime('%d %B').lstrip('0')}"


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _name(t: dict) -> str:
    return f"“{t['title']}”" + (f" ({t['subject']})" if t.get("subject") else "")


def _situation(user_id: int, day: str, at: datetime) -> dict:
    """What's pressing for this student right now: overdue and upcoming work, study done today."""
    with as_user(user_id):
        p = analytics.profile()
        tasks = analytics.my_tasks()
    nowiso = at.isoformat(timespec="seconds")
    pending = [t for t in tasks if not t["done"] and t["kind"] != "event"]
    handins = [t for t in pending if t["kind"] in ("assignment", "project")]
    return {
        "studied": int(one("SELECT COALESCE(SUM(minutes), 0) AS m FROM study_sessions WHERE user_id = ? AND created_at >= ?",
                           (user_id, day))["m"]),  # since midnight of that day
        "limit": p.get("screen_time_limit") or 180,
        "target": p.get("daily_study_target") or 120,
        "handins": handins,
        "overdue": [t for t in handins if t["due_at"] < nowiso],
        "soon": [t for t in pending if nowiso <= t["due_at"] <= (at + timedelta(days=3)).isoformat()],
        "late": at.hour >= 23 or at.hour < 5,
    }


def compose(user_id: int, day: str, total: int, at: datetime | None = None) -> dict:
    """A short, kind nudge that names the student's most pressing piece of work. `at`: the time (tests)."""
    at = at or datetime.now()
    sit = _situation(user_id, day, at)
    studied, limit, target = sit["studied"], sit["limit"], sit["target"]
    overdue, soon, handins = sit["overdue"], sit["soon"], sit["handins"]
    sites = [s["label"] for s in by_site(user_id, day)[:2]] or ["these sites"]
    spent = f"{_duration(total)} on {_join(sites)} today"
    over = f" That's past a healthy {limit} minutes." if total > limit else ""
    name = _name

    if sit["late"]:
        title, body, url = "Time to rest", f"You've spent {spent}. It's late, so put the screen away; sleep is when today's work sticks.", "/#focus"
    elif overdue:
        t = overdue[0]
        title = f"{t['title']} is still waiting"
        body = (f"You've spent {spent}. {name(t)} was due {_when(t['due_at'])}. "
                "Open Peer and submit what you have; a little now beats nothing.")
        url = "/#planner"
    elif soon:
        t = soon[0]
        what = "is due" if t["kind"] in ("assignment", "project") else "is coming up"
        title = f"Back to {t['title']}?"
        body = f"You've spent {spent}. {name(t)} {what} {_when(t['due_at'])}. Give it one 25-minute focus session and see how far you get."
        url = "/#planner"
    elif handins:
        t = handins[0]
        title = f"{t['title']} is pending"
        body = f"You've spent {spent}. {name(t)} isn't submitted yet. Ten focused minutes on it now will make it easier later."
        url = "/#planner"
    elif studied < target:
        title = "Ready to study for a bit?"
        body = f"You've spent {spent}, and studied {studied} of today's {target} minutes. One 25-minute session is a good start."
        url = "/#focus"
    else:
        title = "Time for a screen break"
        body = f"You've spent {spent}. You've done your studying, so stand up, stretch and get some water."
        url = "/#focus"
    return {"title": title, "body": body + over, "url": url}


def nudge_if_due(user_id: int, day: str) -> dict | None:
    """After new totals arrive: the nudge for the highest threshold passed today, unless already sent
    or one went out in the last few minutes."""
    total = minutes_on(user_id, day)
    passed = _thresholds_up_to(total)
    if not passed:
        return None
    sent = rows("SELECT threshold, created_at FROM screen_nudges WHERE user_id = ? AND day = ? AND threshold > 0 "
                "ORDER BY created_at DESC", (user_id, day))
    if sent and max(s["threshold"] for s in sent) >= passed[-1]:
        return None
    if sent and sent[0]["created_at"] > (datetime.now() - timedelta(minutes=COOLDOWN_MINUTES)).isoformat(timespec="seconds"):
        return None
    n = compose(user_id, day, total)
    execute("INSERT INTO screen_nudges (user_id, day, threshold, title, body, url, created_at) VALUES (?,?,?,?,?,?,?)",
            (user_id, day, passed[-1], n["title"], n["body"], n["url"], now()))
    return n


# ---------------------------------------------------------------- the moment a student opens one of these sites

_KIND = {"social": "social media", "video": "a video site", "gaming": "a game site"}
_PLACE = {"social": "social media", "video": "videos", "gaming": "a gaming site"}
# three ways of saying it, taken in turn so the heads-up doesn't become wallpaper
_INTROS = (
    "{label} is {kind}, and it can pull you away from your studies.",
    "You're moving to {place} and getting distracted from your studies.",
    "Heads up: {label} is {kind}. It's easy to lose track of time there.",
)


def compose_arrival(user_id: int, site: str, day: str, at: datetime | None = None, variant: int | None = None) -> dict:
    """'Switching to Instagram?': a kind heads-up each time the student switches to a distracting site,
    pointing at the work that's waiting. Stored as threshold 0 in screen_nudges. `at`, `variant`: tests."""
    at = at or datetime.now()
    info = SITES[site]
    label = info["label"]
    kind = _KIND.get(info["category"], "a distracting site")
    place = _PLACE.get(info["category"], "a distracting site")
    if variant is None:  # the next wording after the last one shown today
        variant = (one("SELECT COUNT(*) AS n FROM screen_nudges WHERE user_id = ? AND day = ? AND threshold = 0",
                       (user_id, day)) or {"n": 0})["n"]
    sit = _situation(user_id, day, at)
    so_far = minutes_on(user_id, day)
    already = f" You've spent {_duration(so_far)} on these sites today." if so_far >= 5 else ""
    title = f"Switching to {label}?"
    intro = _INTROS[variant % len(_INTROS)].format(label=label, kind=kind, place=place)
    if sit["late"]:
        title = f"Opening {label} this late?"
        body, url = f"It's late, and screens keep your brain awake. Sleep now and today's studying will stick.{already}", "/#focus"
    elif sit["overdue"]:
        t = sit["overdue"][0]
        body = f"{intro} {_name(t)} was due {_when(t['due_at'])}; submit what you have first, then take your break.{already}"
        url = "/#planner"
    elif sit["soon"]:
        t = sit["soon"][0]
        what = "is due" if t["kind"] in ("assignment", "project") else "is coming up"
        body = f"{intro} {_name(t)} {what} {_when(t['due_at'])}. Do 25 minutes of it first, then enjoy the break.{already}"
        url = "/#planner"
    elif sit["handins"]:
        t = sit["handins"][0]
        body = f"{intro} {_name(t)} isn't submitted yet. Ten focused minutes on it first?{already}"
        url = "/#planner"
    elif sit["studied"] < sit["target"]:
        body = (f"{intro} You've studied {sit['studied']} of today's {sit['target']} minutes. "
                f"One 25-minute session first, then {label} as a reward?{already}")
        url = "/#focus"
    else:
        title = f"Off to {label}"
        body = f"You've done your studying today, so enjoy it. Set yourself a time limit so it stays a break.{already}"
        url = "/#focus"
    return {"title": title, "body": body, "url": url}


def arrival_nudge(user_id: int, site: str, day: str) -> dict:
    """The heads-up for switching to `site`. Sent every time; the extension decides what counts as a switch."""
    n = compose_arrival(user_id, site, day)
    execute("INSERT INTO screen_nudges (user_id, day, threshold, title, body, url, created_at) VALUES (?,?,0,?,?,?,?)",
            (user_id, day, n["title"], n["body"], n["url"], now()))
    return n


# ---------------------------------------------------------------- time away from Peer (nothing to install)
# While Peer is open, the page itself notices when the student switches to another tab, site or app,
# and for how long. It can't see which site; browsers don't allow that.

AWAY_MIN_SECONDS = 15            # shorter is a glance, not counted
AWAY_MAX_SECONDS = 3 * 3600      # longer is probably a closed laptop, not counted


def _duration_s(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} seconds"
    return _duration(round(seconds / 60))


def record_away(user_id: int, seconds: int, during_focus: bool, started_at: datetime | None = None) -> dict:
    """Store one stretch away from Peer. Returns today's totals."""
    started = started_at or datetime.now() - timedelta(seconds=seconds)
    execute("INSERT INTO away_time (user_id, day, started_at, seconds, during_focus, created_at) VALUES (?,?,?,?,?,?)",
            (user_id, started.date().isoformat(), started.isoformat(timespec="seconds"), seconds, 1 if during_focus else 0, now()))
    return away_today(user_id)


def away_today(user_id: int, day: str | None = None) -> dict:
    day = day or date.today().isoformat()
    stretches = rows("SELECT started_at, seconds, during_focus FROM away_time WHERE user_id = ? AND day = ? ORDER BY started_at DESC",
                     (user_id, day))
    total = sum(s["seconds"] for s in stretches)
    return {
        "minutes": round(total / 60),
        "seconds": total,
        "times": len(stretches),
        "longest_minutes": round(max((s["seconds"] for s in stretches), default=0) / 60),
        "focus_times": sum(1 for s in stretches if s["during_focus"]),
        "headsups": one("SELECT COUNT(*) AS n FROM screen_nudges WHERE user_id = ? AND day = ? AND threshold = -2",
                        (user_id, day))["n"],
        "stretches": [{"started_at": s["started_at"], "seconds": s["seconds"], "minutes": round(s["seconds"] / 60),
                       "focus": bool(s["during_focus"])} for s in stretches[:8]],
    }


_AWAY_TITLES = ("Ready to come back?", "Your work is waiting", "Still with us?")

# getting distracted: a line of motivation in every nudge about it (while away, on coming back, on tapping "Got distracted?")
FOCUS_LINES = (
    "Every time you come back, your focus gets a little stronger.",
    "Focus isn't never drifting. It's coming back, like you're doing now.",
    "Small, steady sessions beat one big cram the night before.",
    "Future you will be glad you finished this.",
    "You don't need to feel motivated to start. Starting brings the motivation.",
    "One focused session today is worth three distracted ones.",
    "Whatever it was will still be there after your session.",
    "You're building a habit that will carry you through exams.",
)
_BACK_TITLES = ("Welcome back", "Good to have you back", "Back on track")


def back_message(user_id: int, seconds: int, during_focus: bool, focus_left: int | None = None,
                 today: dict | None = None, at: datetime | None = None) -> dict:
    """The note when the student comes back to Peer after time on other sites or apps: how long it was,
    a line of motivation, and the one thing to do next. Kind, never a telling-off."""
    at = at or datetime.now()
    day = at.date().isoformat()
    today = today or away_today(user_id, day)
    n = today["times"]
    parts = [f"You were on other sites or apps for {_duration_s(seconds)}."]
    url = ""
    if during_focus and focus_left:
        title = "Back to your focus session"
        parts.append(f"{_duration(max(1, round(focus_left / 60)))} left on your timer. You can finish this.")
    else:
        title = _BACK_TITLES[n % len(_BACK_TITLES)]
        sit = _situation(user_id, day, at)
        if during_focus:
            parts.append("Your focus timer finished while you were away. Start another one when you're ready.")
            url = "/#focus"
        elif sit["late"]:
            parts.append("It's late, so maybe call it a night. Today's work sticks better after sleep.")
        elif sit["overdue"]:
            t = sit["overdue"][0]
            parts.append(f"{_name(t)} was due {_when(t['due_at'])}. Twenty minutes on it now gets it moving.")
            url = "/#planner"
        elif sit["soon"]:
            t = sit["soon"][0]
            what = "is due" if t["kind"] in ("assignment", "project") else "is coming up"
            parts.append(f"{_name(t)} {what} {_when(t['due_at'])}. One focused session now and it's nearly done.")
            url = "/#planner"
        elif sit["studied"] < sit["target"]:
            parts.append(f"You've studied {sit['studied']} of today's {sit['target']} minutes. A 25-minute session now makes a real difference.")
            url = "/#focus"
        else:
            parts.append("You've done today's studying, so enjoy the rest of your break.")
    if n >= 3:
        parts.append(f"That's {n} times away today. A focus session with your phone in another room can help.")
    return {"title": title, "quote": FOCUS_LINES[(n + user_id) % len(FOCUS_LINES)], "body": " ".join(parts), "url": url, "tone": "back"}


def compose_away(user_id: int, seconds: int, during_focus: bool, focus_left: int | None = None,
                 at: datetime | None = None, variant: int | None = None) -> dict:
    """An encouraging nudge while the student is away from Peer, saying for how long. `at`, `variant`: tests."""
    at = at or datetime.now()
    day = at.date().isoformat()
    if variant is None:
        variant = (one("SELECT COUNT(*) AS n FROM screen_nudges WHERE user_id = ? AND day = ? AND threshold = -1",
                       (user_id, day)) or {"n": 0})["n"]
    sit = _situation(user_id, day, at)
    away = f"You've been on other sites or apps for {_duration_s(seconds)}"
    work = ""
    if sit["overdue"]:
        t = sit["overdue"][0]
        work = f" {_name(t)} was due {_when(t['due_at'])}; submit what you have."
    elif sit["soon"]:
        t = sit["soon"][0]
        what = "is due" if t["kind"] in ("assignment", "project") else "is coming up"
        work = f" {_name(t)} {what} {_when(t['due_at'])}."
    elif sit["handins"]:
        work = f" {_name(sit['handins'][0])} isn't submitted yet."
    if sit["late"]:
        return {"title": "Time to rest?", "url": "/#focus",
                "body": f"{away}. It's late, so maybe close the laptop and sleep; today's studying sticks better after a good night."}
    if during_focus:
        left = f"the last {_duration(max(1, round((focus_left or 0) / 60)))}" if focus_left else "your session"
        return {"title": "Your focus session is waiting", "url": "/#focus",
                "body": f"{away} in the middle of your focus session. Come back and finish {left}; you've got this.{work} "
                        + FOCUS_LINES[(variant + user_id) % len(FOCUS_LINES)]}
    if not work and sit["studied"] < sit["target"]:
        work = f" You've studied {sit['studied']} of today's {sit['target']} minutes; one 25-minute session makes a real difference."
    return {"title": _AWAY_TITLES[variant % len(_AWAY_TITLES)], "url": "/#planner" if sit["handins"] or sit["soon"] else "/#focus",
            "body": f"{away}.{work or ' A short break is fine; just make it a short one.'} Come back to Peer when you're ready. "
                    + FOCUS_LINES[(variant + user_id) % len(FOCUS_LINES)]}


def away_nudge(user_id: int, seconds: int, during_focus: bool, focus_left: int | None = None) -> dict:
    n = compose_away(user_id, seconds, during_focus, focus_left)
    execute("INSERT INTO screen_nudges (user_id, day, threshold, title, body, url, created_at) VALUES (?,?,-1,?,?,?,?)",
            (user_id, date.today().isoformat(), n["title"], n["body"], n["url"], now()))
    return n


def leaving_messages(user_id: int, at: datetime | None = None) -> dict:
    """What to say the moment the student leaves Peer: 'You have a task to do...'. The page fetches it
    ahead of time so it can show it instantly. `focus` has a {left} for the minutes left on the timer."""
    at = at or datetime.now()
    sit = _situation(user_id, at.date().isoformat(), at)
    task = ""
    if sit["overdue"]:
        t = sit["overdue"][0]
        task = f"{_name(t)} was due {_when(t['due_at'])}."
    elif sit["soon"]:
        t = sit["soon"][0]
        task = f"{_name(t)} {'is due' if t['kind'] in ('assignment', 'project') else 'is coming up'} {_when(t['due_at'])}."
    elif sit["handins"]:
        task = f"{_name(sit['handins'][0])} isn't submitted yet."
    url = "/#planner" if task else "/#focus"
    if sit["late"]:
        late = {"title": "It's late", "url": "/#focus",
                "body": "Don't get pulled into other sites now. Close the laptop and sleep; today's work sticks better after rest."}
        return {"away": late, "focus": late, "lines": list(FOCUS_LINES)}
    if task:
        away = {"title": "You have a task to do", "body": f"{task} Don't get distracted; come back and finish it.", "url": url}
    elif sit["studied"] < sit["target"]:
        away = {"title": "Don't get distracted", "url": url,
                "body": f"You've studied {sit['studied']} of today's {sit['target']} minutes. Come back to Peer and keep going."}
    else:
        away = {"title": "Don't get distracted", "url": url, "body": "You've done your studying for today, so keep this break a short one."}
    focus = {"title": "Stay with your focus session", "url": "/#focus",
             "body": "You have a task to do, so don't get distracted. {left} left on your focus timer." + (f" {task}" if task else "")}
    return {"away": away, "focus": focus, "lines": list(FOCUS_LINES)}  # lines: for the note when they tap "Got distracted?"


def record_leaving(user_id: int, title: str, body: str) -> None:
    """Keep a note that the heads-up was shown as the student left (threshold -2; not listed with the reminders)."""
    execute("INSERT INTO screen_nudges (user_id, day, threshold, title, body, url, created_at) VALUES (?,?,-2,?,?,'',?)",
            (user_id, date.today().isoformat(), str(title)[:120], str(body)[:400], now()))


# ---------------------------------------------------------------- away on a phone
# A phone pauses Peer's page as soon as another app is in front, so the page can't remind the student
# itself, as it does on a computer. The page tells the server the moment they leave, and the server sends
# the same reminders to that phone by push (notifications.send_away_reminders), until they come back.

# seconds away when a reminder goes out: the same as the page uses on a computer (static/app.js, AWAY)
REMIND_AT = (120, 300, 600, 900, 1200, 1800, 2700, 3600, 5400, 7200, 9000, 10800)
REMIND_AT_FOCUS = (20, 60, 120, 180, 300, 420, 600, 900, 1200, 1500, 1800)


def open_away(user_id: int, token: str, during_focus: bool, focus_left: int | None) -> None:
    """The student has just left Peer on this phone (one stretch per student: leaving again starts afresh)."""
    first = (REMIND_AT_FOCUS if during_focus else REMIND_AT)[0]
    execute("INSERT INTO away_open (user_id, token, started_at, during_focus, focus_left, sent, next_at, created_at) "
            "VALUES (?,?,?,?,?,0,?,?) ON CONFLICT (user_id) DO UPDATE SET token = excluded.token, "
            "started_at = excluded.started_at, during_focus = excluded.during_focus, "
            "focus_left = excluded.focus_left, sent = 0, next_at = excluded.next_at, created_at = excluded.created_at",
            (user_id, token, now(), 1 if during_focus else 0, focus_left, int(time.time()) + first, now()))


def close_away(user_id: int) -> None:
    """Back in Peer: no more reminders."""
    execute("DELETE FROM away_open WHERE user_id = ?", (user_id,))


def leaving_note(user_id: int, during_focus: bool, focus_left: int | None) -> dict:
    """The heads-up for the moment they leave, as the page shows it on a computer."""
    m = leaving_messages(user_id)
    n = dict(m["focus"] if during_focus and focus_left else m["away"])
    minutes = max(1, -(-(focus_left or 0) // 60))
    n["body"] = n["body"].replace("{left}", f"{minutes} minute" + ("" if minutes == 1 else "s"))
    return n


# ---------------------------------------------------------------- the Focus page

def summary(user_id: int) -> dict:
    """Everything the Focus page's Screen time panel shows, for the signed-in student."""
    today = date.today()
    days = [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    auto = {r["day"]: round(int(r["s"]) / 60) for r in rows(
        "SELECT day, SUM(seconds) AS s FROM site_time WHERE user_id = ? AND day >= ? GROUP BY day", (user_id, days[0]))}
    manual = {r["day"]: r["leisure_minutes"] for r in rows(
        "SELECT day, leisure_minutes FROM screen_time WHERE user_id = ? AND day >= ?", (user_id, days[0]))}
    away = {r["day"]: round(int(r["s"]) / 60) for r in rows(
        "SELECT day, SUM(seconds) AS s FROM away_time WHERE user_id = ? AND day >= ? GROUP BY day", (user_id, days[0]))}
    limit = (one("SELECT screen_time_limit FROM users WHERE id = ?", (user_id,)) or {}).get("screen_time_limit") or 180
    sites = by_site(user_id, today.isoformat())
    return {
        "limit": limit,
        "today": {"day": today.isoformat(), "minutes": auto.get(today.isoformat(), 0), "sites": sites},
        "away": away_today(user_id, today.isoformat()),
        "week": [{"day": d, "auto": auto.get(d, 0), "away": away.get(d, 0), "manual": manual.get(d),
                  "total": max(auto.get(d, 0), away.get(d, 0), manual.get(d) or 0)} for d in days],
        # the latest few (switching sites can mean many in a day) and how many there were
        "nudges": rows("SELECT title, body, url, created_at FROM screen_nudges WHERE user_id = ? AND day = ? AND threshold <> -2 "
                       "ORDER BY created_at DESC, id DESC LIMIT 10", (user_id, today.isoformat())),
        "nudges_total": one("SELECT COUNT(*) AS n FROM screen_nudges WHERE user_id = ? AND day = ? AND threshold <> -2",
                            (user_id, today.isoformat()))["n"],
        "devices": devices(user_id),
    }
