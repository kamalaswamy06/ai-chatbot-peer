"""Encouragement for students: a motivational note each time they open Peer (or come back after a long
break), praise when work goes in on time, and kind, guilt-free words when it goes in late.

Everything is written from templates and the student's own situation (name, time of day, what's due,
recent submissions, study streak), so it's instant, works offline, and never says anything unkind.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import analytics
from database import as_user, one, rows
from screentime import _duration_s, _name, _situation, _when

# Shown one at a time, a different one on each visit. Starts with the daily lines on the Chat page.
LINES = analytics.MOTIVATION + [
    "You don't have to feel ready to start. Starting is what makes you ready.",
    "Small steps count. A page today is a page you won't have to do tomorrow.",
    "Every topic in your syllabus once confused the people who now teach it.",
    "Ten minutes of real effort beats an hour of worrying about it.",
    "Asking a question isn't a sign you're behind. It's how you catch up.",
    "You've finished hard things before. This is one more.",
    "A little every day adds up faster than a lot once a week.",
    "A messy first attempt is still a first attempt. You can tidy it later.",
    "Mistakes in practice are just notes on what to practise next.",
    "When it all feels like too much, do the smallest next step.",
    "Be as patient with yourself as you'd be with a friend learning this.",
    "The first five minutes are the hardest. It gets easier after that.",
    "Showing up is half of it, and you've just done that half.",
    "You're building a skill, not just finishing homework.",
    "Aim for progress today, not perfection.",
]

HAND_IN_KINDS = ("assignment", "project")


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _span(delta: timedelta) -> str:
    """'25 minutes', 'an hour', '3 days': roughly how long, the way a person would say it."""
    minutes = max(1, int(delta.total_seconds() // 60))
    n, unit = ((minutes, "minute") if minutes < 60 else (minutes // 60, "hour") if minutes < 24 * 60
               else (minutes // (24 * 60), "day"))
    return ("an hour" if unit == "hour" else f"a {unit}") if n == 1 else _n(n, unit)


def _first_name(user_id: int) -> str:
    u = one("SELECT name FROM users WHERE id = ?", (user_id,)) or {}
    return (u.get("name") or "").split(" ")[0]


def _late(submitted_at: str, due_at: str) -> bool:
    return submitted_at > due_at


# ---------------------------------------------------------------- each time Peer is opened

def _greeting(first: str, at: datetime, back: bool) -> str:
    you = f", {first}" if first else ""
    if back:
        return f"Welcome back{you}"
    if 5 <= at.hour < 12:
        return f"Good morning{you}"
    if 12 <= at.hour < 17:
        return f"Good afternoon{you}"
    if 17 <= at.hour < 23:
        return f"Good evening{you}"
    return f"Still up{you}?"


def visit_message(user_id: int, back_seconds: int | None = None, at: datetime | None = None,
                  variant: int | None = None) -> dict:
    """The note shown each time the student opens Peer, or comes back after a long break (back_seconds).
    A greeting, one motivational line (a different one each time), and a word on what matters today."""
    at = at or datetime.now()
    day = at.date().isoformat()
    if variant is None:  # changes on every visit and every return, so the line doesn't repeat
        variant = one("SELECT COUNT(*) AS n FROM activity WHERE user_id = ? AND kind = 'visit'", (user_id,))["n"] + user_id * 7
        if back_seconds:
            variant += one("SELECT COUNT(*) AS n FROM away_time WHERE user_id = ? AND day = ?", (user_id, day))["n"] + 1
    with as_user(user_id):
        streak = analytics.study_streak()
        pinned = analytics.motivation_of_the_day()["quote"]
    lines = [x for x in LINES if x != pinned]  # not the one already on the Chat page today
    quote = lines[variant % len(lines)]
    sit = _situation(user_id, day, at)

    parts = []
    if back_seconds:
        parts.append(f"You were away for {_duration_s(back_seconds)}.")
    recent = rows("SELECT ct.title, ct.subject, ct.due_at, s.submitted_at FROM submissions s "
                  "JOIN class_tasks ct ON ct.id = s.class_task_id WHERE s.user_id = ? AND s.submitted_at >= ? "
                  "ORDER BY s.submitted_at DESC", (user_id, (at - timedelta(hours=36)).isoformat(timespec="seconds")))
    if recent:
        r = recent[0]
        parts.append(f"You submitted {_name(r)}. Finishing it was the right call, whatever the timing."
                     if _late(r["submitted_at"], r["due_at"])
                     else f"{_name(r)} went in on time. That's how calm exam weeks are made.")
    if sit["late"]:
        parts.append("It's late, so do one small thing if you must, then rest. Sleep is when today's work sticks.")
    elif sit["overdue"]:
        t = sit["overdue"][0]
        parts.append(f"{_name(t)} was due {_when(t['due_at'])}. It isn't too late: submit what you have, "
                     "and twenty minutes on it today gets it moving.")
    elif sit["soon"]:
        t = sit["soon"][0]
        what = "is due" if t["kind"] in HAND_IN_KINDS else "is coming up"
        parts.append(f"{_name(t)} {what} {_when(t['due_at'])}. One focused session today and it's nearly done.")
    elif streak >= 2:
        parts.append(f"That's {streak} days of study in a row. Let's make it {streak + 1}.")
    elif sit["studied"] >= sit["target"]:
        parts.append(f"You've done today's {sit['target']} minutes. Anything more is a bonus.")
    elif not recent:
        parts.append("Nothing due right now: a good time to get ahead, or go over one topic you found hard.")
    return {"title": _greeting(_first_name(user_id), at, bool(back_seconds)), "quote": quote,
            "body": " ".join(parts), "url": "/#planner" if sit["overdue"] or sit["soon"] else "", "tone": "welcome"}


# ---------------------------------------------------------------- submitting an assignment or project

def handin_message(user_id: int, task: dict, submitted_at: str, resubmitted: bool) -> dict:
    """What Peer says when work is submitted: praise when it's on time; kind words, never a telling-off, when it's late."""
    late = _late(submitted_at, task["due_at"])
    when, due = datetime.fromisoformat(submitted_at), datetime.fromisoformat(task["due_at"])
    if resubmitted:
        return {"title": "Updated", "tone": "kind" if late else "praise",
                "body": "Your new version is in, and your teacher will see this one. Improving your work is always worth it."
                if late else "Your new version is in before the deadline. Your teacher will see this one."}

    mine = rows("SELECT s.submitted_at, ct.due_at FROM submissions s JOIN class_tasks ct ON ct.id = s.class_task_id "
                "WHERE s.user_id = ? ORDER BY s.submitted_at DESC", (user_id,))
    if not late:
        run = 0  # on time in a row, this one included
        for s in mine:
            if _late(s["submitted_at"], s["due_at"]):
                break
            run += 1
        spare = due - when
        if spare >= timedelta(days=2):
            body = f"Submitted with {_span(spare)} to spare. That's exactly how exam weeks stay calm."
        elif spare >= timedelta(days=1):
            body = "Submitted a day early. That's one less thing on your mind."
        elif spare >= timedelta(hours=3):
            body = f"Submitted with {_span(spare)} to spare. Your teacher can see it now."
        else:
            body = f"Made it, with {_span(spare)} to spare. Well done for getting it over the line."
        first = not one("SELECT COUNT(*) AS n FROM submissions WHERE class_task_id = ? AND user_id <> ?",
                        (task["id"], user_id))["n"]
        if run >= 3:
            body += f" That's {run} on time in a row. Keep it going."
        elif first:
            body += " You're the first in your class to submit it."
        elif run == 2:
            body += " That's two on time in a row."
        titles = ("Submitted on time", "Nicely done", "On time. Well done")
        return {"title": titles[run % len(titles)], "body": body, "tone": "praise"}

    lates = sum(1 for s in mine if _late(s["submitted_at"], s["due_at"]))
    past = when - due
    if past < timedelta(hours=1):
        body = f"Just {_span(past)} past the deadline, and your work is in. A few minutes doesn't take away the effort you put into it."
    elif past < timedelta(days=1):
        body = "Your work is in, and your teacher can see it now. Finishing it is what matters most; late is far better than not at all."
    else:
        body = f"You came back to it and finished it, {_span(past)} after the deadline. That takes real effort, and your teacher can see it now."
    with as_user(user_id):
        others = [t for t in analytics.task_stats()["overdue"] if not (t["source"] == "class" and t["id"] == task["id"])]
    if others:
        body += f" One down. {_name(others[0])} is next; twenty minutes on it today would get it moving."
    else:
        body += " " + (
            "Don't be hard on yourself. What counts now is the next one, and there's time to start it early.",
            "For the next one, try twenty minutes on the day it's set. Small starts make deadlines feel lighter.",
            "With reminders on (About you), Peer nudges you a day and an hour before each deadline.",
        )[lates % 3]
    titles = ("It's in. Well done for finishing", "Submitted, and that's what counts", "Done, and that matters")
    return {"title": titles[lates % len(titles)], "body": body, "tone": "kind"}


# ---------------------------------------------------------------- a teacher has just set something

TASK_WORD = {"assignment": "assignment", "project": "project", "exam": "test", "event": "class event"}


def new_task_message(task: dict, teacher: str, guide: dict | None) -> dict:
    """'New assignment from Ms Rao': what it is, when it's due, an encouraging word on starting, and study
    material to start from (guide: from guides.guide_for; None for class events)."""
    word = TASK_WORD.get(task["kind"], "task")
    when = _when(task["due_at"])
    if task["kind"] in HAND_IN_KINDS:
        body = f"{_name(task)} is due {when}."
    else:
        body = f"{_name(task)} is {when}."
    if guide:
        body += " " + guide["tip"]
    elif task["kind"] == "event":
        body += " It's on your Plan page."
    return {"title": f"New {word} from {teacher}" if teacher else f"New {word}", "body": body, "tone": "task", "url": "/#planner",
            "links": guide["links"][:4] if guide else [],
            "task": {k: task.get(k) for k in ("title", "subject", "kind", "due_at", "details")} | {"key": f"c{task['id']}"}}


# ---------------------------------------------------------------- ticking off a task

def done_message(user_id: int, task: dict, at: datetime | None = None) -> dict:
    """What Peer says when a task (not one that's submitted) is ticked off, on time or late."""
    at = at or datetime.now()
    if task.get("kind") == "event":
        return {"title": "Crossed off", "body": "One less thing on your list.", "tone": "praise"}
    due = datetime.fromisoformat(task["due_at"])
    if at <= due:
        spare = due - at
        if spare >= timedelta(days=1):
            body = f"Done with {_span(spare)} to spare. One less thing to carry around."
        elif spare >= timedelta(hours=1):
            body = "Done before its deadline. One less thing to carry around."
        else:
            body = "Done, just in time. Well done."
        return {"title": "Nicely done", "body": body, "tone": "praise"}
    body = "Finished late is still finished, and it's one less thing on your mind."
    with as_user(user_id):
        others = [t for t in analytics.task_stats()["overdue"] if t["title"] != task["title"]]
    if others:
        body += f" {_name(others[0])} is next, whenever you're ready."
    return {"title": "Crossed off", "body": body, "tone": "kind"}
