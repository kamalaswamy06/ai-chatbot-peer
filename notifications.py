"""Push notifications through Firebase Cloud Messaging (FCM).

Server side uses the Firebase Admin SDK with a service-account key: the key file's name in
FIREBASE_SERVICE_ACCOUNT (on a computer), or the file's whole contents in that setting (on Vercel,
which has none of your files). Browsers register an FCM token (static/app.js, setupPush). Deadline
reminders and a daily study nudge go to every registered device: every minute while `python app.py`
runs, or from the daily Vercel Cron job in vercel.json (/api/cron/reminders) on Vercel.
Without Firebase settings the app keeps its in-page reminders only.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta

import analytics
import screentime
from database import as_user, execute, now, one, read_snapshot, rows

log = logging.getLogger("peerbot.push")

# Vercel freezes a function as soon as it has replied, so work started in the background may never finish there
SERVERLESS = bool(os.environ.get("VERCEL"))


def _service_account() -> str | dict | None:
    """The Firebase key, as firebase_admin's credentials.Certificate takes it: a file path or the key itself."""
    v = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not v:
        return None
    if v.startswith("{"):  # the key file's contents, pasted in
        try:
            return json.loads(v)
        except ValueError:
            log.warning("FIREBASE_SERVICE_ACCOUNT looks like JSON but isn't valid JSON")
            return None
    path = v if os.path.isabs(v) else os.path.join(os.path.dirname(os.path.abspath(__file__)), v)
    if os.path.isfile(path):
        return path
    try:  # the contents, base64-encoded (some people paste it that way)
        return json.loads(base64.b64decode(v, validate=True))
    except (binascii.Error, ValueError):
        return None


SERVICE_ACCOUNT = _service_account()
WEB_CONFIG = {
    "apiKey": os.environ.get("FIREBASE_API_KEY", "").strip(),
    "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN", "").strip(),
    "projectId": os.environ.get("FIREBASE_PROJECT_ID", "").strip(),
    "messagingSenderId": os.environ.get("FIREBASE_MESSAGING_SENDER_ID", "").strip(),
    "appId": os.environ.get("FIREBASE_APP_ID", "").strip(),
}
VAPID_KEY = os.environ.get("FIREBASE_VAPID_KEY", "").strip()
DAILY_NUDGE_HOUR = int(os.environ.get("PEERBOT_DAILY_NUDGE_HOUR", "18"))

_app = None
_last_error: str | None = None


def client_enabled() -> bool:
    return all(WEB_CONFIG[k] for k in ("apiKey", "projectId", "messagingSenderId", "appId")) and bool(VAPID_KEY)


def server_enabled() -> bool:
    return SERVICE_ACCOUNT is not None


def status(user_id: int | None = None) -> dict:
    devices = one("SELECT COUNT(*) AS c FROM push_tokens WHERE user_id = ?", (user_id,))["c"] if user_id else 0
    return {"enabled": client_enabled() and server_enabled(), "devices": devices, "last_error": _last_error}


def _firebase():
    global _app
    if _app is None:
        import firebase_admin
        from firebase_admin import credentials

        _app = firebase_admin.initialize_app(credentials.Certificate(SERVICE_ACCOUNT))
    return _app


def register_token(user_id: int, token: str) -> None:
    """Link this browser to the signed-in user (a shared computer moves to whoever signed in last)."""
    execute(
        "INSERT INTO push_tokens (user_id, token, created_at) VALUES (?, ?, ?) "
        "ON CONFLICT (token) DO UPDATE SET user_id = excluded.user_id",
        (user_id, token, now()),
    )
    # someone else signed in on this phone: it stops getting the last student's "come back" reminders
    execute("DELETE FROM away_open WHERE token = ? AND user_id <> ?", (token, user_id))


def send(user_ids: list[int], title: str, body: str, url: str = "/") -> int:
    """Send to every registered device of these users. Returns how many deliveries succeeded."""
    if not user_ids or not server_enabled():
        return 0
    marks = ",".join("?" * len(user_ids))
    tokens = [r["token"] for r in rows(f"SELECT token FROM push_tokens WHERE user_id IN ({marks})", tuple(user_ids))]
    return _deliver(tokens, {"title": title, "body": body, "url": url})


def _deliver(tokens: list[str], data: dict) -> int:
    global _last_error
    if not tokens:
        return 0
    from firebase_admin import exceptions, messaging

    sent = 0
    try:
        for i in range(0, len(tokens), 500):  # FCM multicast limit
            batch = tokens[i:i + 500]
            # data-only message: the service worker / page decides how to display it
            resp = messaging.send_each_for_multicast(
                messaging.MulticastMessage(tokens=batch, data=data),
                app=_firebase(),
            )
            sent += resp.success_count
            for token, r in zip(batch, resp.responses):
                if not r.success and isinstance(r.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError)):
                    execute("DELETE FROM push_tokens WHERE token = ?", (token,))  # browser unsubscribed
        _last_error = None
    except (exceptions.FirebaseError, ValueError, OSError) as e:
        _last_error = f"{type(e).__name__}: {e}"
        log.warning("push failed: %s", _last_error)
    return sent


def _send_once(key: str, user_id: int, title: str, body: str, url: str = "/") -> None:
    """Send only if this reminder key hasn't been sent before (safe across restarts)."""
    new_id = execute(
        "INSERT INTO notifications_sent (key, created_at) VALUES (?, ?) ON CONFLICT (key) DO NOTHING RETURNING id",
        (key, now()),
    )
    if new_id:
        send([user_id], title, body, url)


def _send_soon(user_ids: list[int], title: str, body: str, url: str) -> None:
    """In the background, so the request doesn't wait. On Vercel straight away instead (a second or so):
    a background send could be frozen there before it goes out."""
    if SERVERLESS:
        send(user_ids, title, body, url)
    else:
        threading.Thread(target=send, args=(user_ids, title, body, url), daemon=True).start()


def notify_users(user_ids: list[int], title: str, body: str, url: str = "/") -> None:
    """Notify particular students (e.g. their marks are out) without making the request wait."""
    if server_enabled() and user_ids:
        _send_soon(list(user_ids), title, body, url)


def notify_class(class_id: int, title: str, body: str, url: str = "/#planner", exclude: int | None = None) -> None:
    """Tell everyone in the class (e.g. new homework). Runs in the background so posting stays instant."""
    if not server_enabled():
        return
    ids = [r["id"] for r in rows("SELECT id FROM users WHERE class_id = ? AND role = 'student'", (class_id,))
           if r["id"] != exclude]
    if ids:
        _send_soon(ids, title, body, url)


# ---------------------------------------------------------------- away from Peer on a phone
# The phone pauses Peer's page while the student is in another app, so the page asks the server to remind them.
AWAY_TAG = "peer-away"  # one notification at a time: each replaces the last, and coming back closes it


def away_started(user_id: int, token: str, during_focus: bool, focus_left: int | None) -> bool:
    """The student just left Peer on this phone: the heads-up now, and reminders until they're back.
    False if this isn't one of the student's registered devices (or push isn't set up)."""
    if not server_enabled() or not one("SELECT 1 AS ok FROM push_tokens WHERE token = ? AND user_id = ?", (token, user_id)):
        return False
    screentime.open_away(user_id, token, during_focus, focus_left)
    n = screentime.leaving_note(user_id, during_focus, focus_left)
    screentime.record_leaving(user_id, n["title"], n["body"])
    data = {"title": n["title"], "body": n["body"], "url": n.get("url") or "/#planner", "tag": AWAY_TAG}
    if SERVERLESS:
        _deliver([token], data)
    else:
        threading.Thread(target=_deliver, args=([token], data), daemon=True).start()
    return True


def send_away_reminders() -> int:
    """For each student away from Peer on a phone: a reminder at each mark, saying how long it's been
    (the same as the page shows on a computer). Runs every few seconds. Returns how many went out."""
    if not server_enabled():
        return 0
    sent = 0
    nowdt, epoch = datetime.now(), int(time.time())
    for a in rows("SELECT * FROM away_open WHERE next_at <= ?", (epoch,)):
        seconds = int((nowdt - datetime.fromisoformat(a["started_at"])).total_seconds())
        marks = screentime.REMIND_AT_FOCUS if a["during_focus"] else screentime.REMIND_AT
        due = sum(1 for m in marks if seconds >= m)
        if seconds > screentime.AWAY_MAX_SECONDS or a["sent"] >= len(marks) or due <= a["sent"]:
            # too long ago, or already done (a clock out of step): stop
            execute("DELETE FROM away_open WHERE id = ? AND started_at = ?", (a["id"], a["started_at"]))
            continue
        # claim the reminder first, so two checks running at once don't both send it; after the last one, done
        if due >= len(marks):
            claimed = execute("DELETE FROM away_open WHERE id = ? AND sent = ? AND started_at = ?",
                              (a["id"], a["sent"], a["started_at"]))
        else:
            claimed = execute("UPDATE away_open SET sent = ?, next_at = ? WHERE id = ? AND sent = ? AND started_at = ?",
                              (due, epoch - seconds + marks[due], a["id"], a["sent"], a["started_at"]))
        if not claimed:
            continue
        left = a["focus_left"] - seconds if a["focus_left"] else None
        focus = bool(a["during_focus"]) and bool(left and left > 0)
        try:
            n = screentime.away_nudge(a["user_id"], seconds, focus, left if focus else None)
            sent += _deliver([a["token"]], {"title": n["title"], "body": n["body"], "url": n.get("url") or "/#focus",
                                            "tag": AWAY_TAG})
        except Exception:
            log.exception("away reminder failed for user %s", a["user_id"])
    return sent


def _check_user(user_id: int) -> None:
    nowdt = datetime.now()
    with as_user(user_id), read_snapshot():
        tasks = [t for t in analytics.my_tasks() if not t["done"]]
        for t in tasks:
            left = datetime.fromisoformat(t["due_at"]) - nowdt
            for tag, window, when in (("1h", timedelta(hours=1), "within the hour"), ("24h", timedelta(days=1), "within 24 hours")):
                if timedelta(0) < left <= window:
                    _send_once(f"u{user_id}:{t['key']}:{t['due_at']}:{tag}", user_id, t["title"],
                               f"Due {when}." + (" Last call." if tag == "1h" else " Worth a look tonight."), "/#planner")
                    break  # only the most urgent reminder per check

        if nowdt.hour >= DAILY_NUDGE_HOUR:
            studied = one(
                "SELECT COALESCE(SUM(minutes),0) AS m FROM study_sessions WHERE user_id = ? AND substr(created_at,1,10) = ?",
                (user_id, date.today().isoformat()),
            )["m"]
            if not studied:
                m = analytics.motivation_of_the_day()
                _send_once(f"u{user_id}:nudge:{date.today().isoformat()}", user_id, "Got 20 minutes?",
                           f"Nothing logged today yet. {m['quote']}", "/#focus")


def check_and_send() -> None:
    """Reminders for every student who has a device registered."""
    for r in rows("SELECT DISTINCT p.user_id FROM push_tokens p JOIN users u ON u.id = p.user_id WHERE u.role = 'student'"):
        try:
            _check_user(r["user_id"])
        except Exception:
            log.exception("reminder check failed for user %s", r["user_id"])


def start_scheduler(interval: int = 60, away_interval: int = 10) -> None:
    if not server_enabled():
        log.info("Firebase not configured - push reminders disabled")
        return

    def every(seconds, job, name):
        def loop():
            while True:
                try:
                    job()
                except Exception:  # keep the scheduler alive; log and retry next tick
                    log.exception("%s failed", name)
                time.sleep(seconds)
        threading.Thread(target=loop, name=name, daemon=True).start()

    every(interval, check_and_send, "push-reminders")
    every(away_interval, send_away_reminders, "away-reminders")  # students away from Peer on a phone
    log.info("push reminder scheduler started")


SERVICE_WORKER = """// Generated by Peer. Shows Peer's notifications (phones only allow them from a service worker:
// Android Chrome refuses `new Notification()`, and an iPhone allows them only in Peer added to the
// Home Screen), and receives Firebase Cloud Messaging push when that's set up.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
{firebase}
// Tapping a notification: back to Peer (an open Peer if there is one) at the right page
self.addEventListener("notificationclick", (event) => {{
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(self.clients.matchAll({{ type: "window", includeUncontrolled: true }}).then((list) => {{
    const peer = list.find((c) => new URL(c.url).origin === self.location.origin && "focus" in c);
    if (peer) {{ peer.postMessage({{ type: "open", url }}); return peer.focus(); }}
    return self.clients.openWindow(url);
  }}));
}});
"""
FIREBASE_PART = """importScripts("https://www.gstatic.com/firebasejs/{v}/firebase-app-compat.js");
importScripts("https://www.gstatic.com/firebasejs/{v}/firebase-messaging-compat.js");
firebase.initializeApp({config});
// Peer is closed or in the background: show the push (an open Peer in front shows it itself)
firebase.messaging().onBackgroundMessage((payload) => {{
  const d = payload.data || {{}};
  return self.registration.showNotification(d.title || "Peer", {{
    body: d.body || "", icon: "/static/icon-192.png", data: {{ url: d.url || "/" }},
    ...(d.tag ? {{ tag: d.tag, renotify: true }} : {{}}),  // "away" reminders replace each other
  }});
}});
"""
FIREBASE_JS_VERSION = "13.4.0"


def service_worker_js() -> str:
    firebase = (FIREBASE_PART.format(v=FIREBASE_JS_VERSION, config=json.dumps(WEB_CONFIG)) if client_enabled()
                else "// Firebase push isn't set up on this server: Peer's own notifications only.\n")
    return SERVICE_WORKER.format(firebase=firebase)
