"""Study material for a teacher's task: what to read up on, and links to free material online.

The AI (Groq) picks the topics once per task, from its title, paper and details; the result
is saved and shared by the whole class. The links are *search* links on free, reputable sites (YouTube
lectures, NPTEL, GeeksforGeeks, Wikipedia) built from those topics, so the AI never invents
a URL and no link points at a page that doesn't exist. No books are suggested. Offline, the topics come
from the task itself.
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote_plus

import bot
from database import execute, now, one

KINDS = {"assignment": "assignment", "project": "project", "exam": "test"}

TIPS = (
    "Twenty minutes on it today is all it takes to get going. You've got this.",
    "Start by reading the question twice and jotting down what you already know. The rest follows.",
    "Make a rough outline first; a messy plan beats a blank page.",
    "Pick the part that looks easiest and start there. Momentum does the rest.",
)

PROMPT = """A teacher has just set this {kind} for a BCA undergraduate (Bengaluru City University).
Paper: {subject}
Title: {title}
Teacher's notes: {details}

Help the student find the right study material. Don't suggest or name any books or textbooks.
Reply with JSON only, no other text:
{{"topics": ["3 to 5 short topic names the student should read up on, each usable as a web search phrase"],
 "tip": "one warm, specific sentence (under 25 words) on how to make a start"}}"""


def _clean(items, limit: int, length: int) -> list[str]:
    out = []
    for x in items if isinstance(items, list) else []:
        x = " ".join(str(x).split())[:length]
        if x and x.lower() not in {o.lower() for o in out}:
            out.append(x)
    return out[:limit]


def _ask_ai(task: dict) -> dict | None:
    text = bot.complete(PROMPT.format(kind=KINDS.get(task["kind"], "task"), subject=task.get("subject") or "not given",
                                      title=task["title"], details=(task.get("details") or "none")[:800]),
                        max_tokens=1500, context=False)
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    topics = [t[:1].upper() + t[1:] for t in _clean(data.get("topics"), 5, 70)]
    if not topics:
        return None
    tip = " ".join(str(data.get("tip") or "").split())[:220]
    return {"topics": topics, "tip": tip, "ai": True}


def _links(task: dict, topics: list[str]) -> list[dict]:
    subject = task.get("subject") or ""
    main = topics[0]
    search = lambda q: "https://www.google.com/search?q=" + quote_plus(q)
    links = [
        {"site": "YouTube", "title": f"Video lectures: {main}",
         "url": "https://www.youtube.com/results?search_query=" + quote_plus(f"{main} {subject} lecture".strip())},
        {"site": "NPTEL", "title": f"NPTEL course: {subject or main}", "url": search(f"site:nptel.ac.in {subject or main}")},
        {"site": "GeeksforGeeks", "title": f"Explanations and examples: {main}", "url": search(f"site:geeksforgeeks.org {main}")},
    ]
    links += [{"site": "Wikipedia", "title": t, "url": "https://en.wikipedia.org/wiki/Special:Search?search=" + quote_plus(t)}
              for t in topics[:4]]
    return links


def guide_for(task: dict) -> dict:
    """Topics, a tip on starting, and links, for a class task (made once with the AI, then saved)."""
    row = one("SELECT data FROM task_guides WHERE class_task_id = ?", (task["id"],))
    data = json.loads(row["data"]) if row else None
    if not data:
        data = _ask_ai(task)
        if data:  # only AI answers are kept; offline ones are rebuilt, so they improve once the AI is back
            execute("INSERT INTO task_guides (class_task_id, data, created_at) VALUES (?,?,?) ON CONFLICT (class_task_id) DO NOTHING",
                    (task["id"], json.dumps(data), now()))
        else:
            data = {"topics": [task["title"]], "tip": "", "ai": False}
    tip = data.get("tip") or TIPS[task["id"] % len(TIPS)]
    return {"topics": data["topics"], "tip": tip, "ai": bool(data.get("ai")), "links": _links(task, data["topics"])}
