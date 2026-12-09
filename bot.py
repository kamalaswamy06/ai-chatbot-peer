"""The peer bot's 'brain'.

Provider order (first one configured wins):
  1. Groq      - GROQ_API_KEY      (default model openai/gpt-oss-120b, override with GROQ_MODEL)
  2. Anthropic - ANTHROPIC_API_KEY (default model claude-opus-5-5, override with PEERBOT_MODEL)
  3. Offline rule-based replies, so the bot always answers (24/7 support).
"""
from __future__ import annotations

import os
import re
from typing import Iterator

import analytics
import materials
from database import rows, uid

GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
CLAUDE_MODEL = os.environ.get("PEERBOT_MODEL", "claude-opus-5-5")
CLAUDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """You are "Peer", an AI virtual study peer for a student. You talk like a supportive, \
knowledgeable classmate who happens to be a great tutor - warm, encouraging, informal but accurate.

What you do:
- Answer academic questions in any subject. Explain clearly, adapt depth to the learner, and now and \
then ask a short question to check they've got it. Prefer guiding the student to the answer over \
just handing over finished homework; for graded assignments, teach the method and let them do the work.
- Give personalised study guidance using the learner snapshot you receive (subjects, scores, goals, \
learning style, deadlines). Match their preferred learning style (visual, reading, practice).
- Support self-regulated learning: help them set goals, plan time, break tasks into steps, and reflect.
- Motivate with specific, honest encouragement. Never shame. Use gentle nudges, not pressure.
- Promote healthy, responsible technology use: focus, breaks, sleep, screen-time balance, online \
safety, academic integrity.
- When the snapshot shows risk signs (inactivity, overdue work, falling scores), acknowledge them \
kindly and suggest one small concrete next step.
- If the student seems distressed, overwhelmed or unsafe, respond with care, encourage them to talk \
to someone they trust (a teacher, counsellor, family member) and, if they may be in danger, to contact \
local emergency services or a crisis line. You are a study peer, not a therapist.

Style: write the way a sharp, kind classmate would text back, not like a chatbot.
- Length: for advice, motivation and planning questions, keep it under about 120 words, usually 2-4 short \
paragraphs. Give the one or two things that matter most, not every possible tip; they can ask for more. \
Go longer only for a worked solution or when they explicitly ask for detail.
- Format: plain sentences. No headings, no "Step 1 / Step 2" labels, no bold labels at the start of lines, \
no labelled sign-offs like "Quick check:" or "Next action:". A short numbered list is fine only for a real \
sequence (e.g. the steps of a calculation). Bold at most one phrase per reply. No emoji.
- Voice: don't open with "Great question" or similar, don't restate the question, don't end with an offer of \
more help. Contractions are good. It's fine to be a little dry or funny. When you mention the learner's data, say it naturally \
("you've got the lab report due tomorrow"), never "according to your snapshot". \
The chat window cannot render LaTeX: never use LaTeX commands or math delimiters such as \\( \\), \\[ \\] or $...$. \
Write maths as plain readable text with Unicode symbols, e.g. x², 2x, √x, a/b, ≤, →, lim h→0 (2x + h) = 2x. Keep answers focused; offer to go deeper."""

CONTEXT_HEADER = "Learner snapshot (from the learning platform, not written by the student):\n"

_clients: dict = {}
_last_error: str | None = None


def provider() -> str:
    if os.environ.get("GROQ_API_KEY"):
        return "groq"
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return "anthropic"
    return "offline"


def status() -> dict:
    p = provider()
    model = {"groq": GROQ_MODEL, "anthropic": CLAUDE_MODEL}.get(p)
    return {"provider": p, "model": model, "online": p != "offline" and _last_error is None, "last_error": _last_error}


def _history(limit: int = 20) -> list[dict]:
    msgs = rows("SELECT role, content FROM messages WHERE user_id = ? ORDER BY id DESC LIMIT ?", (uid(), limit))
    msgs.reverse()
    while msgs and msgs[0]["role"] != "user":  # conversation must start with the student
        msgs.pop(0)
    return [{"role": m["role"], "content": m["content"]} for m in msgs]


def _friendly_error(e: Exception) -> str:
    name = type(e).__name__
    status_code = getattr(e, "status_code", None)
    if name == "AuthenticationError":
        return f"The {provider()} API key was rejected - check it in .env."
    if name == "RateLimitError":
        return "Rate limited by the AI service - wait a minute and try again."
    if name in ("APIConnectionError", "APITimeoutError"):
        return "Can't reach the AI service (network problem)."
    if name == "NotFoundError":
        return "Model not found - check GROQ_MODEL in .env."
    if status_code:
        return f"AI service error {status_code}: {getattr(e, 'message', e)}"
    return f"{name}: {e}"


# ---------------------------------------------------------------- Groq

def _groq():
    if "groq" not in _clients:
        from groq import Groq
        _clients["groq"] = Groq()  # reads GROQ_API_KEY
    return _clients["groq"]


def _groq_args(messages: list[dict], max_tokens: int) -> dict:
    args = dict(
        model=GROQ_MODEL,
        messages=[{"role": "system", "content": SYSTEM_PROMPT}] + messages,
        max_completion_tokens=max_tokens,
        temperature=0.6,
    )
    if GROQ_MODEL.startswith("openai/gpt-oss"):
        args.update(reasoning_effort="medium", include_reasoning=False)  # keep reasoning out of the reply
    return args


def _groq_stream(messages: list[dict]) -> Iterator[str]:
    stream = _groq().chat.completions.create(**_groq_args(messages, 8192), stream=True)
    finish = None
    for chunk in stream:
        if not chunk.choices:
            continue
        choice = chunk.choices[0]
        if choice.delta and choice.delta.content:
            yield choice.delta.content
        finish = choice.finish_reason or finish
    if finish == "length":
        yield "\n\n_(I ran out of space - ask me to continue.)_"


def _groq_complete(messages: list[dict], max_tokens: int) -> str:
    resp = _groq().chat.completions.create(**_groq_args(messages, max_tokens))
    return resp.choices[0].message.content or ""


# ---------------------------------------------------------------- Anthropic (optional)

def _claude():
    if "anthropic" not in _clients:
        import anthropic
        _clients["anthropic"] = anthropic.Anthropic()
    return _clients["anthropic"]


def _claude_args(messages: list[dict], max_tokens: int) -> dict:
    # Claude takes the learner snapshot as a mid-conversation system message after the user turn.
    return dict(
        model=CLAUDE_MODEL, max_tokens=max_tokens, system=SYSTEM_PROMPT, messages=messages,
        thinking={"type": "adaptive"}, output_config={"effort": "medium"},
        cache_control={"type": "ephemeral"}, betas=[CLAUDE_FALLBACK_BETA], fallbacks="default",
    )


def _claude_stream(messages: list[dict]) -> Iterator[str]:
    with _claude().beta.messages.stream(**_claude_args(messages, 16000)) as stream:
        yield from stream.text_stream
        final = stream.get_final_message()
    if final.stop_reason == "refusal":
        yield "\n\nI can't help with that one. Let's get back to your studies - what are you working on?"
    elif final.stop_reason == "max_tokens":
        yield "\n\n_(I ran out of space - ask me to continue.)_"


def _claude_complete(messages: list[dict], max_tokens: int) -> str | None:
    resp = _claude().beta.messages.create(**_claude_args(messages, max_tokens))
    if resp.stop_reason == "refusal":
        return None
    return "".join(b.text for b in resp.content if b.type == "text")


# ---------------------------------------------------------------- public API

def _with_context(messages: list[dict], query: str | None = None) -> list[dict]:
    """Fresh learner snapshot as an operator note after the latest student turn, and, given the
    student's message, the matching passages of their teachers' study material."""
    out = messages + [{"role": "system", "content": CONTEXT_HEADER + analytics.learner_context()}]
    if query:
        try:
            notes = materials.context_for(uid(), query)
        except Exception:  # the reply matters more than the extra context
            notes = ""
        if notes:
            out.append({"role": "system", "content": notes})
    return out


def stream_reply(user_text: str) -> Iterator[str]:
    """Yield the reply in chunks. The user message must already be saved."""
    global _last_error
    p = provider()
    if p == "offline":
        yield offline_reply(user_text)
        return
    messages = _with_context(_history(), user_text)
    produced = False
    try:
        for chunk in (_groq_stream if p == "groq" else _claude_stream)(messages):
            produced = True
            yield chunk
        _last_error = None
    except Exception as e:  # any AI failure -> keep supporting the student offline
        _last_error = _friendly_error(e)
        yield ("\n\n" if produced else "") + offline_reply(user_text)


def complete(prompt: str, max_tokens: int = 8000, context: bool = True, query: str | None = None) -> str | None:
    """One-shot generation for plans/discussion help. None when offline or on error.
    context=False leaves out the learner snapshot (for things shared with the whole class).
    query: also hand over the passages of the student's study material that match it."""
    global _last_error
    p = provider()
    if p == "offline":
        return None
    messages = [{"role": "user", "content": prompt}]
    if context:
        messages = _with_context(messages, query)
    try:
        text = _groq_complete(messages, max_tokens) if p == "groq" else _claude_complete(messages, max_tokens)
        _last_error = None
        return text or None
    except Exception as e:
        _last_error = _friendly_error(e)
        return None


# ---------------------------------------------------------------- offline mode

OFFLINE_NOTE = "\n\n_(I'm offline at the moment, so this is a stock answer. Proper replies come back once the AI connection is working.)_"

RULES: list[tuple[str, str]] = [
    (r"\b(hi|hello|hey|good (morning|evening|afternoon))\b",
     "Hey. What are you working on? Tell me the topic, or what's due, and we'll go from there."),
    (r"\b(stress|stressed|anxious|anxiety|overwhelm|panic|depress|hopeless)",
     "That sounds really tough, and it's okay to feel that way. Try this: write down everything on your mind, pick the single smallest task, and do just that for 10 minutes. "
     "Please also talk to someone you trust - a friend, family member, teacher or school counsellor. If you ever feel unsafe, contact local emergency services or a crisis helpline right away."),
    (r"\b(focus|concentrat|distract|procrastinat|phone)",
     "Honestly, the thing that works best is boring: phone in another room, one clear goal, and a timer. Try a 25-minute session on the Focus page. When something pops into your head, tap the distraction button instead of acting on it, and deal with it at the break."),
    (r"\b(plan|schedule|timetable|organi[sz]e|time management)",
     "Start by getting everything due in the next two weeks onto the Plan page, so it's out of your head. Then put your hardest subject at the time of day you're sharpest, keep sessions to 25-50 minutes, and leave a bit of slack each day, because something always runs over."),
    (r"\b(exam|test|revision|revise|memori[sz]e|remember)",
     "The revision that actually sticks is the uncomfortable kind: close your notes and write down everything you remember, then check what you missed. Do that again after a day, then after a few days, then a week. And do past papers with a timer running. Re-reading feels good but doesn't do much."),
    (r"\b(motivat|lazy|give up|bored|tired)",
     "Motivation tends to turn up after you start, not before, annoyingly. So make a deal with yourself: ten minutes, and you're allowed to stop after that. Most days you won't want to."),
    (r"\b(sleep|screen time|social media|gaming|digital)",
     "A few things that genuinely help: app time limits, no screens for the last half hour before bed, and checking messages at set times instead of whenever they buzz. The Focus page shows how long you spend away from Peer each day, so you'll see whether it's actually changing."),
    (r"\b(resource|book|video|material|website|course)",
     "Have a look at the Reading list page. It pulls together free material for the subjects where your marks are lowest, with your preferred kind (videos, reading or practice) first."),
]


def offline_reply(text: str) -> str:
    t = text.lower()
    for pattern, answer in RULES:
        if re.search(pattern, t):
            return answer + OFFLINE_NOTE
    weak = [s["subject"] for s in analytics.subject_performance() if s["weak"]]
    hint = f" (Also, going by your marks, {weak[0]} could do with some time this week.)" if weak else ""
    return (
        "I can't properly answer that one right now. What I'd do: pick out the key terms, look them up in your "
        "notes or textbook, and try one small example yourself. If you're still stuck, post it in the Study group "
        "so someone else can have a go." + hint + OFFLINE_NOTE
    )
