"""Learner analytics: monitoring, progress tracking, risk detection, nudges,
adaptive interventions, motivation, digital-habit guidance and resources.

All rule-based and transparent, so a teacher/researcher can see why the bot
flagged something. Thresholds live in one place (THRESHOLDS) for tuning.

Every function works on the current learner (database.uid()). A learner's work
is their private tasks plus their class's homework (class_tasks), each with
their own done/not-done status.
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus

from database import one, read_snapshot, rows, uid

THRESHOLDS = {
    "inactive_days": 3,          # no activity for this many days -> participation risk
    "weak_subject_pct": 60,      # average below this -> weak subject
    "failing_pct": 50,           # recent average below this -> academic risk
    "score_drop_pct": 10,        # recent avg this much below earlier avg -> declining
    "study_drop_ratio": 0.5,     # this week's minutes < 50% of last week -> declining
    "low_engagement": 40,        # engagement score below this -> risk
    "distractions_per_25min": 2, # focus quality threshold
}


# ---------------------------------------------------------------- helpers

def _since(days: int) -> str:
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")


def profile() -> dict:
    return one(
        "SELECT id, name, login, role, class_id, course, subjects, goals, learning_style, "
        "daily_study_target, screen_time_limit, created_at, last_seen_at FROM users WHERE id = ?",
        (uid(),),
    ) or {}


def class_subjects(class_id: int | None = None) -> list[str]:
    """The subject list the teacher set for the class (the learner's class by default)."""
    cid = class_id if class_id is not None else profile().get("class_id")
    if not cid:
        return []
    return [r["name"] for r in rows("SELECT name FROM class_subjects WHERE class_id = ? ORDER BY LOWER(name)", (cid,))]


def _study_minutes(start_days_ago: int, end_days_ago: int = 0) -> int:
    r = one(
        "SELECT COALESCE(SUM(minutes),0) AS m FROM study_sessions WHERE user_id = ? AND created_at >= ? AND created_at < ?",
        (uid(), _since(start_days_ago), _since(end_days_ago) if end_days_ago else "9999"),
    )
    return int(r["m"])


# ---------------------------------------------------------------- tasks: private + class homework

def my_tasks() -> list[dict]:
    """Private tasks and class items, merged. `key` is 'p<id>' or 'c<id>'."""
    me = uid()
    out = []
    for t in rows("SELECT * FROM tasks WHERE user_id = ?", (me,)):
        out.append({**t, "key": f"p{t['id']}", "source": "mine", "posted_by_name": None,
                    "posted_by_role": None, "details": "", "mine": True})
    p = profile()
    if p.get("class_id"):
        for t in rows(
            "SELECT ct.*, COALESCE(s.done, 0) AS done, u.name AS posted_by_name, u.role AS posted_by_role "
            "FROM class_tasks ct "
            "LEFT JOIN class_task_status s ON s.class_task_id = ct.id AND s.user_id = ? "
            "LEFT JOIN users u ON u.id = ct.posted_by "
            "WHERE ct.class_id = ?",
            (me, p["class_id"]),
        ):
            out.append({**t, "key": f"c{t['id']}", "source": "class", "mine": t["posted_by"] == me})
    return sorted(out, key=lambda t: (t["done"], t["due_at"]))


def task_stats() -> dict:
    nowiso = datetime.now().isoformat(timespec="seconds")
    soon = (datetime.now() + timedelta(days=3)).isoformat(timespec="seconds")
    month = _since(30)
    tasks = my_tasks()
    recent = [t for t in tasks if t["created_at"] >= month and t["kind"] != "event"]
    done = sum(1 for t in recent if t["done"])
    return {
        "total": len(recent),
        "done": done,
        "completion_rate": round(100 * done / len(recent)) if recent else None,
        "overdue": [t for t in tasks if not t["done"] and t["due_at"] < nowiso and t["kind"] != "event"],
        "upcoming": [t for t in tasks if not t["done"] and nowiso <= t["due_at"] < soon],
    }


def completed_tasks(days: int = 7) -> list[dict]:
    """Tasks the student finished (ticked off or submitted) in the last `days` days, newest first, each once.
    When comes from the activity log; a task that has been un-ticked since doesn't count."""
    done = {}
    for t in my_tasks():
        if t["done"] and t["kind"] != "event":
            done.setdefault(t["title"], t)
            done.setdefault(t["title"][:80], t)  # submissions log the first 80 characters
    out, seen = [], set()
    for a in rows("SELECT kind, detail, created_at FROM activity WHERE user_id = ? AND kind IN ('task_done', 'submit') "
                  "AND created_at >= ? ORDER BY created_at DESC", (uid(), _since(days))):
        t = done.get(a["detail"])
        if not t or t["key"] in seen:
            continue
        seen.add(t["key"])
        out.append({"title": t["title"], "subject": t.get("subject") or "", "kind": t["kind"], "done_at": a["created_at"],
                    "submitted": a["kind"] == "submit", "on_time": a["created_at"] <= t["due_at"]})
    return out


# ---------------------------------------------------------------- monitoring

def activity_summary(days: int = 7) -> dict:
    """Interaction patterns over the last `days` days."""
    me = uid()
    acts = rows("SELECT kind, created_at FROM activity WHERE user_id = ? AND created_at >= ?", (me, _since(days)))
    by_kind: dict[str, int] = {}
    active_days = set()
    hours: dict[int, int] = {}
    for a in acts:
        by_kind[a["kind"]] = by_kind.get(a["kind"], 0) + 1
        ts = datetime.fromisoformat(a["created_at"])
        active_days.add(ts.date())
        hours[ts.hour] = hours.get(ts.hour, 0) + 1
    last = one("SELECT MAX(created_at) AS t FROM activity WHERE user_id = ? AND kind != 'visit'", (me,))
    days_inactive = None
    if last and last["t"]:
        days_inactive = (date.today() - datetime.fromisoformat(last["t"]).date()).days
    peak_hour = max(hours, key=hours.get) if hours else None

    first_day = date.today() - timedelta(days=days - 1)
    per_day = {
        r["day"]: int(r["m"])
        for r in rows(
            "SELECT substr(created_at,1,10) AS day, SUM(minutes) AS m FROM study_sessions "
            "WHERE user_id = ? AND created_at >= ? GROUP BY substr(created_at,1,10)",
            (me, first_day.isoformat()),
        )
    }
    daily = [{"day": (first_day + timedelta(days=i)).isoformat(),
              "minutes": per_day.get((first_day + timedelta(days=i)).isoformat(), 0)} for i in range(days)]
    return {
        "by_kind": by_kind,
        "active_days": len(active_days),
        "days_inactive": days_inactive,
        "peak_hour": peak_hour,
        "daily_study": daily,
    }


# ---------------------------------------------------------------- progress

KIND_LABEL = {"assignment": "Assignment", "internal": "Internal assessment", "seminar": "Seminar", "project": "Project"}


def my_marks() -> list[dict]:
    """The learner's marks, all entered by teachers: assignments, internal assessment, seminar, project.
    Oldest first. Sheets where the teacher left this student blank (absent / not marked) are skipped."""
    return rows(
        "SELECT m.score, m.remarks, m.updated_at, i.id AS item_id, i.kind, i.subject, i.title, i.max_score, "
        "i.created_at AS taken_at, u.name AS teacher_name "
        "FROM marks m JOIN assessment_items i ON i.id = m.item_id LEFT JOIN users u ON u.id = i.teacher_id "
        "WHERE m.user_id = ? AND m.score IS NOT NULL ORDER BY i.created_at, i.id",
        (uid(),),
    )


def subject_performance() -> list[dict]:
    data = my_marks()
    subjects: dict[str, list[float]] = {}
    for a in data:
        pct = 100 * a["score"] / a["max_score"] if a["max_score"] else 0
        subjects.setdefault(a["subject"], []).append(pct)
    out = []
    for s, pcts in subjects.items():
        avg = sum(pcts) / len(pcts)
        out.append({
            "subject": s,
            "average": round(avg, 1),
            "latest": round(pcts[-1], 1),
            "count": len(pcts),
            "trend": round(pcts[-1] - pcts[-2], 1) if len(pcts) >= 2 else None,
            "weak": avg < THRESHOLDS["weak_subject_pct"],
        })
    return sorted(out, key=lambda x: x["average"])


def score_history() -> list[dict]:
    return [
        {
            "subject": a["subject"],
            "title": a["title"],
            "pct": round(100 * a["score"] / a["max_score"], 1) if a["max_score"] else 0,
            "taken_at": a["taken_at"],
            "kind": a["kind"],
        }
        for a in my_marks()
    ]


def focus_stats(days: int = 7) -> dict:
    s = one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(minutes),0) AS m, COALESCE(SUM(distractions),0) AS d "
        "FROM study_sessions WHERE user_id = ? AND created_at >= ?",
        (uid(), _since(days)),
    )
    per25 = (s["d"] / (s["m"] / 25)) if s["m"] else 0
    return {
        "sessions": s["n"],
        "minutes": int(s["m"]),
        "distractions": int(s["d"]),
        "distractions_per_25min": round(per25, 2),
    }


def screen_time_stats(days: int = 7) -> dict:
    """Leisure screen time per day: the time Peer saw them away on other sites or apps while it was open,
    what the optional Peer Focus browser extension counted, or minutes logged by hand before that question
    was removed, whichever is largest (they overlap, so they aren't added)."""
    limit = profile().get("screen_time_limit") or 180
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    manual = {r["day"]: r["leisure_minutes"] for r in rows(
        "SELECT day, leisure_minutes FROM screen_time WHERE user_id = ? AND day >= ?", (uid(), since))}
    auto = {r["day"]: round(int(r["s"]) / 60) for r in rows(
        "SELECT day, SUM(seconds) AS s FROM site_time WHERE user_id = ? AND day >= ? GROUP BY day", (uid(), since))}
    away = {r["day"]: round(int(r["s"]) / 60) for r in rows(  # time away from Peer while it was open
        "SELECT day, SUM(seconds) AS s FROM away_time WHERE user_id = ? AND day >= ? GROUP BY day", (uid(), since))}
    data = [{"day": d, "leisure_minutes": max(manual.get(d) or 0, auto.get(d) or 0, away.get(d) or 0)}
            for d in sorted(set(manual) | set(auto) | set(away))]
    over = [d for d in data if d["leisure_minutes"] > limit]
    avg = round(sum(d["leisure_minutes"] for d in data) / len(data)) if data else None
    return {"limit": limit, "days": data, "days_over_limit": len(over), "average": avg}


def engagement_score() -> dict:
    """0-100 composite over the last 7 days, with its parts shown."""
    target = (profile().get("daily_study_target") or 120) * 7
    act = activity_summary(7)
    tasks = task_stats()
    focus = focus_stats(7)
    interactions = act["by_kind"].get("chat", 0) + act["by_kind"].get("post", 0)

    parts = {
        "Active days": round(30 * act["active_days"] / 7),
        "Study time": round(30 * min(focus["minutes"] / target, 1)) if target else 0,
        "Task completion": round(20 * (tasks["completion_rate"] or 0) / 100) if tasks["total"] else 10,
        "Interaction": round(10 * min(interactions / 10, 1)),
        "Focus quality": round(
            10 * max(0, 1 - focus["distractions_per_25min"] / (2 * THRESHOLDS["distractions_per_25min"]))
        ) if focus["sessions"] else 0,
    }
    maxes = {"Active days": 30, "Study time": 30, "Task completion": 20, "Interaction": 10, "Focus quality": 10}
    return {"score": sum(parts.values()), "parts": parts, "max": maxes}


# ---------------------------------------------------------------- risk

def risk_assessment() -> dict:
    """Signs of reduced participation and academic risk, each with evidence."""
    factors = []
    act = activity_summary(7)
    if act["days_inactive"] is not None and act["days_inactive"] >= THRESHOLDS["inactive_days"]:
        factors.append({
            "code": "inactive", "weight": 3,
            "label": "Reduced participation",
            "evidence": f"No learning activity for {act['days_inactive']} days.",
        })
    elif act["days_inactive"] is None and (datetime.now() - datetime.fromisoformat(profile().get("created_at") or datetime.now().isoformat())).days >= THRESHOLDS["inactive_days"]:
        factors.append({
            "code": "inactive", "weight": 3,
            "label": "Reduced participation",
            "evidence": "Hasn't done any learning activity since joining.",
        })

    this_week, last_week = _study_minutes(7), _study_minutes(14, 7)
    if last_week > 0 and this_week < THRESHOLDS["study_drop_ratio"] * last_week:
        factors.append({
            "code": "study_drop", "weight": 2,
            "label": "Study time dropping",
            "evidence": f"{this_week} min this week vs {last_week} min last week.",
        })

    tasks = task_stats()
    if tasks["overdue"]:
        n = len(tasks["overdue"])
        factors.append({
            "code": "overdue", "weight": 2 if n < 3 else 3,
            "label": "Overdue work",
            "evidence": f"{n} {'task' if n == 1 else 'tasks'} past due: " + ", ".join(t["title"] for t in tasks["overdue"][:3]),
        })

    hist = score_history()
    if len(hist) >= 3:
        recent_avg = sum(h["pct"] for h in hist[-3:]) / 3
        if recent_avg < THRESHOLDS["failing_pct"]:
            factors.append({
                "code": "low_scores", "weight": 3,
                "label": "Low recent scores",
                "evidence": f"Last 3 assessments average {recent_avg:.0f}%.",
            })
        if len(hist) >= 6:
            earlier = sum(h["pct"] for h in hist[-6:-3]) / 3
            if earlier - recent_avg >= THRESHOLDS["score_drop_pct"]:
                factors.append({
                    "code": "score_drop", "weight": 2,
                    "label": "Scores declining",
                    "evidence": f"Average fell from {earlier:.0f}% to {recent_avg:.0f}%.",
                })

    st = screen_time_stats(7)
    if st["days_over_limit"] >= 3:
        factors.append({
            "code": "screen_time", "weight": 1,
            "label": "High leisure screen time",
            "evidence": f"Over the {st['limit']} min limit on {st['days_over_limit']} of the last 7 days.",
        })

    focus = focus_stats(7)
    if focus["sessions"] >= 2 and focus["distractions_per_25min"] > THRESHOLDS["distractions_per_25min"]:
        factors.append({
            "code": "distracted", "weight": 1,
            "label": "Frequent distractions",
            "evidence": f"{focus['distractions_per_25min']} distractions per 25 minutes of study.",
        })

    eng = engagement_score()
    if eng["score"] < THRESHOLDS["low_engagement"]:
        factors.append({
            "code": "low_engagement", "weight": 2,
            "label": "Low engagement",
            "evidence": f"Engagement score {eng['score']}/100 this week.",
        })

    points = sum(f["weight"] for f in factors)
    level = "low" if points <= 2 else "moderate" if points <= 5 else "high"
    return {"level": level, "points": points, "factors": factors}


# ---------------------------------------------------------------- interventions

INTERVENTIONS = {
    "inactive": ("Do one small thing today", "A single 15-minute focus session. That's it. Getting back into the habit matters more than the amount.", "focus"),
    "study_drop": ("Put three sessions in the diary", "Pick three times this week and add them to Plan, so it's a decision you've already made.", "planner"),
    "overdue": ("Shrink the overdue task", "Ask Peer to split it into 20-minute pieces, then do only the first piece.", "chat"),
    "low_scores": ("Find the actual gap", "Ask for a short quiz on your weakest subject. Usually it's one or two topics, not the whole subject.", "chat"),
    "score_drop": ("Look at what changed", "Your marks dipped. Compare how you studied before and after, and try testing yourself instead of re-reading.", "progress"),
    "screen_time": ("Phone in another room", "Just for your next session. It's the single most effective focus trick there is.", "focus"),
    "distracted": ("Go shorter", "Try 15-minute sessions with notifications off, and build back up from there.", "focus"),
    "low_engagement": ("Talk to someone about it", "Post one question, or answer one, in the study group today.", "discuss"),
}


def adaptive_interventions(risk: dict | None = None) -> list[dict]:
    risk = risk or risk_assessment()
    out = []
    for f in sorted(risk["factors"], key=lambda f: -f["weight"]):
        title, text, target = INTERVENTIONS[f["code"]]
        out.append({"title": title, "text": text, "target": target, "reason": f["label"], "code": f["code"], "evidence": f["evidence"]})
    return out


# ---------------------------------------------------------------- class progress (peer awareness)

def class_progress(class_id: int) -> dict[int, dict]:
    """For each class item: how many students have ticked it off, out of how many."""
    students = one("SELECT COUNT(*) AS c FROM users WHERE class_id = ? AND role = 'student'", (class_id,))["c"]
    counts = {
        r["class_task_id"]: r["n"]
        for r in rows(
            "SELECT s.class_task_id, COUNT(*) AS n FROM class_task_status s "
            "JOIN class_tasks ct ON ct.id = s.class_task_id JOIN users u ON u.id = s.user_id "
            "WHERE ct.class_id = ? AND s.done = 1 AND u.role = 'student' GROUP BY s.class_task_id",
            (class_id,),
        )
    }
    return {"students": students, "done": counts}


# ---------------------------------------------------------------- nudges

def _when(due: datetime) -> str:
    hrs = max(0, int((due - datetime.now()).total_seconds() // 3600))
    if hrs < 1:
        return "within the hour"
    if hrs < 24:
        return f"in {hrs} {'hour' if hrs == 1 else 'hours'}"
    if due.date() == date.today() + timedelta(days=1):
        return "tomorrow"
    return f"on {due.strftime('%A')}"


def nudges() -> list[dict]:
    """Short, positive, specific prompts toward a better behaviour."""
    out = []
    tasks = task_stats()
    p = profile()
    progress = class_progress(p["class_id"]) if p.get("class_id") else None
    for t in tasks["upcoming"][:3]:
        text = f"{t['title']}, due {_when(datetime.fromisoformat(t['due_at']))}."
        if t["source"] == "class" and progress and progress["students"] > 1:
            n = progress["done"].get(t["id"], 0)
            if n:
                text += f" {n} of {progress['students']} classmates have finished it."
        out.append({"type": "reminder", "text": text})
    for t in tasks["overdue"][:2]:
        out.append({"type": "reminder", "text": f"{t['title']} is overdue. Twenty minutes on it today would still help."})
    # work submitted during the last day: praise if on time, kind words if late
    for s in rows("SELECT ct.title, ct.due_at, s.submitted_at FROM submissions s JOIN class_tasks ct ON ct.id = s.class_task_id "
                  "WHERE s.user_id = ? AND s.submitted_at >= ? ORDER BY s.submitted_at DESC LIMIT 2", (uid(), _since(1))):
        out.append({"type": "praise", "text": f"{s['title']} went in on time. Well done." if s["submitted_at"] <= s["due_at"]
                    else f"{s['title']} is submitted. Finishing it is what counts."})

    today_min = one(
        "SELECT COALESCE(SUM(minutes),0) AS m FROM study_sessions WHERE user_id = ? AND substr(created_at,1,10) = ?",
        (uid(), date.today().isoformat()),
    )["m"]
    target = p.get("daily_study_target") or 120
    if today_min == 0:
        out.append({"type": "nudge", "text": "No study logged yet today. Ten minutes is a perfectly good start."})
    elif today_min < target:
        out.append({"type": "nudge", "text": f"{today_min} of today's {target} minutes done. One more session would about do it."})
    else:
        out.append({"type": "praise", "text": f"You've done today's {target} minutes."})

    streak = study_streak()
    if streak >= 2:
        out.append({"type": "praise", "text": f"{streak} days in a row now."})

    weak = [s for s in subject_performance() if s["weak"]]
    if weak:
        out.append({"type": "nudge", "text": f"{weak[0]['subject']} is where your marks are lowest. Worth starting there while you're fresh."})

    st = screen_time_stats(1)
    if st["days"] and st["days"][-1]["leisure_minutes"] > st["limit"]:
        out.append({"type": "habit", "text": "Screen time went over yesterday. Maybe leave the phone outside the bedroom tonight."})

    hour = datetime.now().hour
    if hour >= 23 or hour < 5:
        out.append({"type": "habit", "text": "It's late. Sleep is when today's studying actually sticks, so consider stopping here."})
    return out


def study_streak() -> int:
    days = {r["d"] for r in rows("SELECT DISTINCT substr(created_at,1,10) AS d FROM study_sessions WHERE user_id = ?", (uid(),))}
    streak, d = 0, date.today()
    if d.isoformat() not in days:
        d -= timedelta(days=1)
    while d.isoformat() in days:
        streak += 1
        d -= timedelta(days=1)
    return streak


# ---------------------------------------------------------------- motivation & habits

MOTIVATION = [
    "If a topic feels confusing, that usually means you're right at the edge of learning it.",
    "You don't need a perfect day. You need a slightly-better-than-nothing day.",
    "Re-reading feels productive. Closing the book and testing yourself actually is.",
    "Start with the task you're avoiding. It's rarely as bad as the avoiding.",
    "Twenty focused minutes beats two distracted hours.",
    "Getting something wrong in practice is cheaper than getting it wrong in the exam.",
    "The people who seem to 'just get it' mostly practised when no one was watching.",
    "Write the question you're stuck on in one sentence. Half the time, that's the answer.",
    "Sleep is part of studying, not a break from it.",
    "Pick one thing. Finish it. Then pick the next.",
]

DIGITAL_HABITS = [
    "Turn on Do Not Disturb while you study. Each interruption costs you several minutes of getting back into it.",
    "Keep your phone out of reach (another room) while studying.",
    "Use the 20-20-20 rule: every 20 minutes, look 20 feet away for 20 seconds.",
    "Put screens away half an hour before bed. Your sleep (and tomorrow's memory) will thank you.",
    "Close unrelated browser tabs before you start a session.",
    "Check messages at planned times, not whenever a notification arrives.",
    "Think before you post: be kind, check facts, protect personal information.",
    "Use strong, unique passwords and never share your login with classmates.",
    "Cite what you use. Copying without credit is plagiarism, even from a website.",
    "Take a 5-minute movement break after each focus session.",
]


def motivation_of_the_day() -> dict:
    rnd = random.Random(date.today().toordinal() * 1000 + uid())
    eng = engagement_score()["score"]
    if eng >= 70:
        context = "You've had a good week. Same again tomorrow?"
    elif eng >= 40:
        context = "The week's going alright. A couple more sessions and it'll be a good one."
    else:
        context = "Quiet week so far, which is fine. Today's a good day to pick it back up."
    return {"quote": rnd.choice(MOTIVATION), "context": context, "habit_tip": rnd.choice(DIGITAL_HABITS)}


# ---------------------------------------------------------------- resources

STUDY_SKILLS = [
    {"title": "Active recall & spaced repetition (Wikipedia)", "url": "https://en.wikipedia.org/wiki/Spaced_repetition"},
    {"title": "Learning How to Learn (Coursera, free to audit)", "url": "https://www.coursera.org/learn/learning-how-to-learn"},
    {"title": "Pomodoro Technique (Wikipedia)", "url": "https://en.wikipedia.org/wiki/Pomodoro_Technique"},
]


def recommend_resources(subject: str | None = None) -> list[dict]:
    """Search links on reputable free platforms for weak/selected subjects."""
    p = profile()
    style = p.get("learning_style", "mixed")
    if subject:
        targets = [subject]
    else:
        perf = subject_performance()
        targets = [s["subject"] for s in perf if s["weak"]] or [s["subject"] for s in perf[:2]]
        if not targets:
            targets = class_subjects()[:2]

    out = []
    for subj in targets:
        q = quote_plus(subj)
        links = [
            ("Khan Academy", f"https://www.khanacademy.org/search?page_search_query={q}", "practice"),
            ("MIT OpenCourseWare", f"https://ocw.mit.edu/search/?q={q}", "reading"),
            ("YouTube lectures", f"https://www.youtube.com/results?search_query={q}+lecture", "visual"),
            ("Wikipedia overview", f"https://en.wikipedia.org/wiki/Special:Search?search={q}", "reading"),
            ("OpenStax free textbooks", f"https://openstax.org/search?q={q}", "reading"),
        ]
        links.sort(key=lambda l: 0 if l[2] == style else 1)  # preferred format first
        out.append({"subject": subj, "links": [{"title": t, "url": u, "format": f} for t, u, f in links]})
    out.append({"subject": "Study skills", "links": [dict(x, format="reading") for x in STUDY_SKILLS]})
    return out


# ---------------------------------------------------------------- bot context

def learner_context() -> str:
    """Compact snapshot handed to the language model each turn (one database round trip)."""
    with read_snapshot():
        p = profile()
        perf = subject_performance()
        risk = risk_assessment()
        tasks = task_stats()
        focus = focus_stats(7)
        lines = [
            f"Learner: {p.get('name')}; course: {p.get('course') or 'n/a'}; class subjects: {', '.join(class_subjects()) or 'n/a'}",
            f"Goals: {p.get('goals') or 'n/a'}; preferred learning style: {p.get('learning_style')}",
            f"Daily study target: {p.get('daily_study_target')} min. Study this week: {focus['minutes']} min over {focus['sessions']} sessions.",
            f"Engagement score: {engagement_score()['score']}/100. Risk level: {risk['level']}.",
        ]
        if perf:
            lines.append("Subject averages: " + "; ".join(f"{s['subject']} {s['average']}%" for s in perf))
        if risk["factors"]:
            lines.append("Concerns: " + "; ".join(f"{f['label']} ({f['evidence']})" for f in risk["factors"]))

        def describe(t):
            who = " (class homework)" if t["source"] == "class" and t["posted_by_role"] == "teacher" else \
                  f" (shared by {t['posted_by_name']})" if t["source"] == "class" else ""
            return f"{t['title']}{who}, {t['kind']}, due {t['due_at'][:16]}"

        if tasks["upcoming"]:
            lines.append("Due soon: " + "; ".join(describe(t) for t in tasks["upcoming"]))
        if tasks["overdue"]:
            lines.append("Overdue: " + "; ".join(t["title"] for t in tasks["overdue"]))
        lines.append(f"Current local time: {datetime.now().strftime('%A %d %B %Y, %H:%M')}")
        return "\n".join(lines)


# ---------------------------------------------------------------- teacher view

def student_summary(teacher_subjects: list[str] | None = None) -> dict:
    """What a teacher sees about one student: no chats, just signals.
    `teacher_subjects` adds the student's average in the subjects that teacher teaches."""
    p = profile()
    risk = risk_assessment()
    act = activity_summary(7)
    perf = subject_performance()
    tasks = task_stats()
    wanted = {s.lower() for s in teacher_subjects or []}
    in_mine = [s for s in perf if s["subject"].lower() in wanted]
    return {
        "id": p["id"],
        "name": p["name"],
        "last_seen_at": p.get("last_seen_at"),
        "days_inactive": act["days_inactive"],
        "active_days": act["active_days"],
        "study_minutes": focus_stats(7)["minutes"],
        "engagement": engagement_score()["score"],
        "risk": risk,
        "average": round(sum(s["average"] for s in perf) / len(perf)) if perf else None,
        "average_mine": round(sum(s["average"] for s in in_mine) / len(in_mine)) if in_mine else None,
        "overdue": len(tasks["overdue"]),
    }
