"""Push notifications through Firebase Cloud Messaging (FCM).

Server side uses the Firebase Admin SDK with a service-account key file.
Browsers register an FCM token (see static/push.js); a background scheduler
sends deadline reminders and a daily study nudge to every registered device.
Without Firebase settings the app keeps its in-page reminders only.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime, timedelta

import analytics
from database import as_user, execute, now, one, read_snapshot, rows

log = logging.getLogger("peerbot.push")

SERVICE_ACCOUNT = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
if SERVICE_ACCOUNT and not os.path.isabs(SERVICE_ACCOUNT):  # relative to the app folder
    SERVICE_ACCOUNT = os.path.join(os.path.dirname(os.path.abspath(__file__)), SERVICE_ACCOUNT)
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
    return bool(SERVICE_ACCOUNT) and os.path.isfile(SERVICE_ACCOUNT)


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


def send(user_ids: list[int], title: str, body: str, url: str = "/") -> int:
    """Send to every registered device of these users. Returns how many deliveries succeeded."""
    global _last_error
    if not user_ids or not server_enabled():
        return 0
    marks = ",".join("?" * len(user_ids))
    tokens = [r["token"] for r in rows(f"SELECT token FROM push_tokens WHERE user_id IN ({marks})", tuple(user_ids))]
    if not tokens:
        return 0
    from firebase_admin import exceptions, messaging

    sent = 0
    try:
        for i in range(0, len(tokens), 500):  # FCM multicast limit
            batch = tokens[i:i + 500]
            # data-only message: the service worker / page decides how to display it
            resp = messaging.send_each_for_multicast(
                messaging.MulticastMessage(tokens=batch, data={"title": title, "body": body, "url": url}),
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


def notify_users(user_ids: list[int], title: str, body: str, url: str = "/") -> None:
    """Notify particular students (e.g. their marks are out) without making the request wait."""
    if server_enabled() and user_ids:
        threading.Thread(target=send, args=(list(user_ids), title, body, url), daemon=True).start()


def notify_class(class_id: int, title: str, body: str, url: str = "/#planner", exclude: int | None = None) -> None:
    """Tell everyone in the class (e.g. new homework). Runs in the background so posting stays instant."""
    if not server_enabled():
        return
    ids = [r["id"] for r in rows("SELECT id FROM users WHERE class_id = ? AND role = 'student'", (class_id,))
           if r["id"] != exclude]
    if ids:
        threading.Thread(target=send, args=(ids, title, body, url), daemon=True).start()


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


def start_scheduler(interval: int = 60) -> None:
    if not server_enabled():
        log.info("Firebase not configured - push reminders disabled")
        return

    def loop():
        while True:
            try:
                check_and_send()
            except Exception:  # keep the scheduler alive; log and retry next tick
                log.exception("reminder check failed")
            time.sleep(interval)

    threading.Thread(target=loop, name="push-reminders", daemon=True).start()
    log.info("push reminder scheduler started")


SERVICE_WORKER = """// Generated by Peer - Firebase Cloud Messaging service worker
importScripts("https://www.gstatic.com/firebasejs/{v}/firebase-app-compat.js");
importScripts("https://www.gstatic.com/firebasejs/{v}/firebase-messaging-compat.js");
firebase.initializeApp({config});
const messaging = firebase.messaging();
messaging.onBackgroundMessage((payload) => {{
  const d = payload.data || {{}};
  self.registration.showNotification(d.title || "Peer", {{
    body: d.body || "", icon: "/static/icon.svg", data: {{ url: d.url || "/" }},
  }});
}});
self.addEventListener("notificationclick", (event) => {{
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(clients.matchAll({{ type: "window", includeUncontrolled: true }}).then((list) => {{
    for (const c of list) {{ if ("focus" in c) {{ c.navigate(url); return c.focus(); }} }}
    return clients.openWindow(url);
  }}));
}});
"""
FIREBASE_JS_VERSION = "13.4.0"


def service_worker_js() -> str:
    import json

    return SERVICE_WORKER.format(v=FIREBASE_JS_VERSION, config=json.dumps(WEB_CONFIG))
