"use strict";

// ------------------------------------------------------------ helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { location.href = "/login"; throw new Error("signed out"); }
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).error || msg; } catch {}
    toast(msg);
    throw new Error(msg);
  }
  return res.json();
}

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2800);
}

const formData = (form) => Object.fromEntries(new FormData(form).entries());
const fmtDate = (iso) => new Date(iso).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const fmtDay = (iso) => new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
const fmtWeekday = (iso) => new Date(iso + "T12:00").toLocaleDateString([], { weekday: "short" });
const hourLabel = (h) => (h === 0 ? "midnight" : h === 12 ? "noon" : h < 12 ? `${h} am` : `${h - 12} pm`);

// Minimal, safe Markdown (escape first, then format).
function md(src) {
  const blocks = [];
  // models sometimes space maths with hair-thin Unicode spaces, which render cramped ("ify=f(x)")
  src = String(src ?? "").replace(/[ -   ]/g, " ");
  let s = esc(src).replace(/```(\w*)\n?([\s\S]*?)```/g, (_, l, code) => {
    blocks.push(`<pre><code>${code}</code></pre>`);
    return `\u0000${blocks.length - 1}\u0000`;
  });
  const inline = (t) => t
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
    .replace(/(^|\W)_([^_\n]+)_(?=\W|$)/g, "$1<em>$2</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const out = [];
  let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const line of s.split("\n")) {
    let m;
    if ((m = line.match(/^\u0000(\d+)\u0000$/))) { close(); out.push(blocks[+m[1]]); }
    else if (/^\s*\|.*\|\s*$/.test(line)) {  // Markdown table row
      const cells = line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;  // the |---|---| divider
      if (list !== "table") { close(); out.push("<table>"); list = "table"; out.push(`<tr>${cells.map((c) => `<th>${inline(c)}</th>`).join("")}</tr>`); }
      else out.push(`<tr>${cells.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`);
    }
    else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { close(); out.push("<hr>"); }
    else if ((m = line.match(/^\s*&gt;\s?(.*)/))) { close(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); }
    else if ((m = line.match(/^(#{1,4})\s+(.*)/))) { close(); out.push(`<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`); }
    else if ((m = line.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; } out.push(`<li>${inline(m[1])}</li>`); }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; } out.push(`<li>${inline(m[1])}</li>`); }
    else if (!line.trim()) { close(); }
    else { close(); out.push(`<p>${inline(line)}</p>`); }
  }
  close();
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
}

// ------------------------------------------------------------ tabs
// who's signed in: { user, cls }
let ME = null;
const isTeacher = () => ME && ME.user.role === "teacher";

function showTab(name) {
  const btn = $(`.tabs button[data-tab="${name}"]`);
  if (!btn || btn.hidden) name = isTeacher() ? "class" : "chat";
  $$(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${name}`));
  ({ planner: loadTasks, focus: loadDashboard, progress: loadProgress, discuss: loadDiscussions, resources: loadResources,
     profile: loadProfile, chat: loadDashboard, class: loadRoster, homework: loadHomework }[name] || (() => {}))();
  history.replaceState(null, "", `#${name}`);
}

// ------------------------------------------------------------ class subjects (set by the teacher)
function renderSubjects() {
  const subjects = (ME.cls && ME.cls.subjects) || [];
  const names = subjects.map((s) => s.name);
  const mine = subjects.filter((s) => s.mine).map((s) => s.name);
  $$("select[data-subjects]").forEach((sel) => {
    const keep = sel.value;
    const mode = sel.dataset.subjects;  // optional | required | mine (teacher posting homework)
    const list = mode === "mine" ? mine : names;
    const first = !list.length
      ? `<option value="" disabled selected>${isTeacher() ? "Add the subjects you teach on Your class first" : "No subjects set by your teachers yet"}</option>`
      : mode === "required" ? '<option value="" disabled selected>Pick a subject</option>' : '<option value="">No particular subject</option>';
    sel.innerHTML = first + list.map((n) => `<option>${esc(n)}</option>`).join("");
    if (list.includes(keep)) sel.value = keep;
  });
  $("#subject-list").innerHTML = names.map((n) => `<option value="${esc(n)}">`).join("");  // reading-list search hints
  $("#my-subjects").textContent = subjects.length
    ? subjects.map((s) => s.teacher_name ? `${s.name} (${s.teacher_name})` : s.name).join(", ")
    : "None yet. Your teachers will add them.";
  $("#subject-list-edit").innerHTML = subjects.map((s) => s.mine
    ? `<li class="mine">${esc(s.name)} <span class="who">you</span><button class="icon-btn" data-del-subject="${s.id}" data-name="${esc(s.name)}" aria-label="Remove ${esc(s.name)}" title="Remove">×</button></li>`
    : `<li>${esc(s.name)} <span class="who">${esc(s.teacher_name || "no teacher")}</span></li>`).join("")
    || '<li class="empty">No subjects yet. Add the ones you teach in this class.</li>';
}

$("#subject-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  ME.cls.subjects = await api("/api/class/subjects", { method: "POST", body: formData(e.target) });
  e.target.reset();
  renderSubjects();
  toast("Added. It's yours in this class, and students can pick it now.");
});
$("#subject-list-edit").addEventListener("click", async (e) => {
  const id = e.target.dataset.delSubject;
  if (!id) return;
  if (!confirm(`Remove ${e.target.dataset.name}? Marks and homework already saved under it stay as they are.`)) return;
  ME.cls.subjects = await api(`/api/class/subjects/${id}`, { method: "DELETE" });
  renderSubjects();
});

function applyRole() {
  const role = ME.user.role;
  $$("[data-role]").forEach((el) => { el.hidden = el.dataset.role !== role; });
  let n = 0;
  $$(".tabs button").forEach((b) => { if (!b.hidden) b.querySelector(".n").textContent = String(++n).padStart(2, "0"); });
  $("#me-name").textContent = ME.user.name;
  $("#me-class").textContent = ME.cls && !isTeacher() ? ME.cls.name : "";
  if (isTeacher()) {
    $("#class-switch").innerHTML = (ME.classes || []).map((c) =>
      `<option value="${c.id}" ${ME.cls && c.id === ME.cls.id ? "selected" : ""}>${esc(c.name)}</option>`).join("");
  }
}

$("#class-switch").addEventListener("change", async (e) => {
  await api(`/api/teacher/classes/${e.target.value}/switch`, { method: "POST" });
  location.hash = "#class";
  location.reload();
});

$("#logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  location.href = "/login";
});
$$(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

// ------------------------------------------------------------ status
async function loadStatus() {
  const s = await api("/api/status");
  const { ai } = s;
  const el = $("#status");
  el.classList.toggle("online", ai.online);
  const NAMES = { groq: "Groq", anthropic: "Claude", supabase: "Supabase", sqlite: "this computer" };
  el.textContent = ai.online
    ? `Connected to ${NAMES[ai.provider] || ai.provider}. Notes saved in ${NAMES[s.database]}.`
    : `Answering offline for now. Notes saved in ${NAMES[s.database]}.`;
  el.title = [
    ai.online ? `AI: ${ai.provider} (${ai.model})` : `AI: ${ai.last_error || "add GROQ_API_KEY to .env and restart"}`,
    `Database: ${s.database === "supabase" ? "Supabase (PostgreSQL)" : "local SQLite file"}`,
    `Push notifications: ${s.push.enabled ? `${s.push.devices} device(s) registered` : "Firebase not configured"}`,
  ].join("\n");
}

// ------------------------------------------------------------ chat
function setBody(msgEl, role, content) {
  const body = $(".body", msgEl);
  if (role === "assistant") { body.classList.add("md"); body.innerHTML = md(content); }
  else body.textContent = content;
}

function addMsg(role, content) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.innerHTML = `<div class="who">${role === "assistant" ? "Peer" : "You"}</div><div class="body"></div>`;
  setBody(div, role, content);
  $("#messages").appendChild(div);
  div.scrollIntoView({ block: "end" });
  return div;
}

async function loadChat() {
  const msgs = await api("/api/chat");
  $("#messages").innerHTML = "";
  if (!msgs.length) {
    addMsg("assistant", "Hey. I'm Peer. Think of me as the friend in your class who's annoyingly good at explaining things, and who's awake at 2am.\n\nTell me what you're working on, or what's due, and we'll take it from there. If you fill in *About you* first, I'll stop giving generic advice.");
  }
  msgs.forEach((m) => addMsg(m.role, m.content));
}

async function sendChat(text) {
  if (!text.trim()) return;
  const btn = $("#send-btn");
  btn.disabled = true;
  addMsg("user", text);
  const bubble = addMsg("assistant", "");
  bubble.classList.add("typing");
  let full = "";
  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text }) });
    if (!res.ok) throw new Error((await res.json()).error || res.statusText);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      full += dec.decode(value, { stream: true });
      bubble.classList.remove("typing");
      setBody(bubble, "assistant", full);
      bubble.scrollIntoView({ block: "end" });
    }
  } catch (e) {
    bubble.classList.remove("typing");
    setBody(bubble, "assistant", `Sorry, that didn't go through (${e.message}). Try sending it again?`);
  } finally {
    btn.disabled = false;
    loadStatus();
    loadDashboard();
  }
}

$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = $("#chat-input");
  const text = t.value;
  t.value = "";
  sendChat(text);
});
$("#chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); }
});
$$(".chip").forEach((c) => c.addEventListener("click", () => sendChat(c.dataset.prompt)));

// ------------------------------------------------------------ dashboard (sidebar, focus tab)
const NUDGE_TAG = { reminder: "due", nudge: "idea", praise: "nice", habit: "habit" };
let dash = null;

async function loadDashboard(visit = false) {
  dash = await api(`/api/dashboard${visit ? "?visit=1" : ""}`);
  const m = dash.motivation;
  $("#motivation-card").innerHTML = `<p class="label">Pinned for today</p><blockquote>${esc(m.quote)}</blockquote><p>${esc(m.context)}</p>`;
  $("#nudge-list").innerHTML = dash.nudges.map((n) =>
    `<li><span class="tag ${n.type}">${NUDGE_TAG[n.type] || "note"}</span>${esc(n.text)}</li>`).join("")
    || "<li>Nothing pressing right now. Enjoy it.</li>";
  $("#habit-tip").textContent = m.habit_tip;
  const f = dash.focus;
  $("#focus-stats").innerHTML = statTiles([
    [f.sessions, f.sessions === 1 ? "session" : "sessions"], [f.minutes, "minutes"],
    [f.distractions_per_25min, "distractions per 25 min"], [dash.streak, dash.streak === 1 ? "day in a row" : "days in a row"],
  ]);
  const st = dash.screen_time;
  $("#screen-summary").textContent = st.average == null ? "Nothing logged yet."
    : `You've averaged ${st.average} minutes a day this week, against the ${st.limit} you said you're happy with.` +
      (st.days_over_limit ? ` You went over on ${st.days_over_limit} ${st.days_over_limit === 1 ? "day" : "days"}.` : " You stayed under every day.");
  return dash;
}

const statTiles = (items) => items.map(([v, l]) => `<div class="stat"><div class="v">${esc(v)}</div><div class="l">${esc(l)}</div></div>`).join("");

// ------------------------------------------------------------ planner & reminders
async function loadTasks() {
  const tasks = await api("/api/tasks");
  const now = Date.now();
  // skip class events that are long past; keep your own items until you remove them
  const visible = tasks.filter((t) => t.source === "mine" || !(t.done || t.kind === "event") || new Date(t.due_at) > now - 7 * 864e5);
  $("#task-list").innerHTML = visible.map((t) => {
    const due = new Date(t.due_at).getTime();
    const overdue = !t.done && due < now && t.kind !== "event";
    const soon = !t.done && !overdue && due > now && due - now < 48 * 3600e3;
    const badge = overdue ? '<span class="badge overdue">overdue</span>' : soon ? '<span class="badge soon">soon</span>' : "";
    const from = t.source === "class"
      ? `<span class="from ${t.posted_by_role === "teacher" ? "teacher" : ""}">${t.posted_by_role === "teacher" ? "from " + esc(t.posted_by_name) : "shared by " + esc(t.mine ? "you" : t.posted_by_name)}</span>`
      : "";
    const crowd = t.source === "class" && t.class_size > 1 && t.kind !== "event"
      ? `<span class="crowd" title="Classmates who have ticked this off">${t.class_done} of ${t.class_size} done</span>` : "";
    const canRemove = t.source === "mine" || t.mine;
    return `<li class="${t.done ? "done" : ""} ${t.source}">
      <input type="checkbox" data-key="${t.key}" ${t.done ? "checked" : ""} aria-label="Mark done">
      <div class="t-main"><div class="t-title">${esc(t.title)} ${from}</div>
        <div class="t-meta">${esc(t.subject || t.kind)} · ${t.done ? "done" : whenDue(t.due_at)} ${badge} ${crowd}</div>
        ${t.details ? `<div class="t-details">${esc(t.details)}</div>` : ""}</div>
      ${canRemove ? `<button class="icon-btn" data-del="${t.key}" aria-label="Remove" title="Remove">remove</button>` : ""}</li>`;
  }).join("") || '<li class="muted">Nothing on the list. Add your next deadline on the left and I\'ll keep an eye on it.</li>';
}

// "tomorrow at 5 pm", "Thursday at 9 am", "3 days ago": how a person would say it
function whenDue(iso) {
  const d = new Date(iso), now = new Date();
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const diff = Math.round((day(d) - day(now)) / 864e5);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: d.getMinutes() ? "2-digit" : undefined }).toLowerCase();
  if (diff === 0) return d < now ? `was due today at ${time}` : `today at ${time}`;
  if (diff === 1) return `tomorrow at ${time}`;
  if (diff === -1) return "was due yesterday";
  if (diff < -1) return `was due ${-diff} days ago`;
  if (diff < 7) return `${d.toLocaleDateString([], { weekday: "long" })} at ${time}`;
  return d.toLocaleDateString([], { day: "numeric", month: "short" }) + ` at ${time}`;
}

$("#task-list").addEventListener("change", async (e) => {
  if (e.target.matches("input[type=checkbox]")) {
    await api(`/api/tasks/${e.target.dataset.key}`, { method: "PATCH", body: { done: e.target.checked } });
    if (e.target.checked) toast("Crossed off.");
    loadTasks();
  }
});
$("#task-list").addEventListener("click", async (e) => {
  const key = e.target.dataset.del;
  if (!key) return;
  if (key.startsWith("c") && !confirm("This removes it for the whole class. Carry on?")) return;
  await api(`/api/tasks/${key}`, { method: "DELETE" });
  loadTasks();
});
$("#task-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = formData(e.target);
  data.share = !!data.share;
  await api("/api/tasks", { method: "POST", body: data });
  e.target.reset();
  toast(data.share ? "Shared. Everyone in your class can see it now." : "Added. I'll remind you.");
  loadTasks();
});

$("#plan-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = $("#plan-output");
  const btn = $("button", e.target);
  btn.disabled = true;
  out.classList.add("muted");
  out.textContent = "Working it out around your deadlines…";
  try {
    const { plan } = await api("/api/study-plan", { method: "POST", body: formData(e.target) });
    out.classList.remove("muted");
    out.innerHTML = md(plan);
  } finally { btn.disabled = false; loadStatus(); }
});

// Notifications: Firebase Cloud Messaging push when configured (works with the tab closed),
// otherwise in-page browser notifications while Peer is open.
let pushActive = false;

const loadScript = (src) => new Promise((ok, fail) => {
  const el = document.createElement("script");
  el.src = src; el.onload = ok; el.onerror = () => fail(new Error(`Couldn't load ${src}`));
  document.head.appendChild(el);
});

async function setupPush(askPermission) {
  const cfg = await api("/api/push/config");
  if (!cfg.enabled || !("serviceWorker" in navigator) || !("Notification" in window)) return false;
  if (askPermission && (await Notification.requestPermission()) !== "granted") return false;
  if (Notification.permission !== "granted") return false;
  if (!window.firebase) {
    const base = `https://www.gstatic.com/firebasejs/${cfg.sdkVersion}`;
    await loadScript(`${base}/firebase-app-compat.js`);
    await loadScript(`${base}/firebase-messaging-compat.js`);
  }
  if (!firebase.apps.length) firebase.initializeApp(cfg.config);
  const messaging = firebase.messaging();
  const reg = await navigator.serviceWorker.register("/firebase-messaging-sw.js");
  const token = await messaging.getToken({ vapidKey: cfg.vapidKey, serviceWorkerRegistration: reg });
  if (!token) return false;
  await api("/api/push/register", { method: "POST", body: { token } });
  if (!pushActive) {
    messaging.onMessage(({ data = {} }) => {  // app open in the foreground
      toast(`${data.title}: ${data.body}`);
      new Notification(data.title || "Peer", { body: data.body, icon: "/static/icon.svg" });
      loadDashboard();
    });
  }
  pushActive = true;
  return true;
}

$("#notify-btn").addEventListener("click", async () => {
  if (!("Notification" in window)) return toast("This browser can't show notifications, sorry.");
  try {
    if (await setupPush(true)) { toast("Done. Reminders will reach you even with this tab closed."); loadStatus(); return; }
  } catch (e) { console.error(e); toast(`Couldn't turn them on: ${e.message}`); return; }
  toast(Notification.permission === "granted" ? "On, but only while this tab is open."
    : "Your browser is blocking notifications. Click the padlock next to the address to allow them.");
});
$("#push-test-btn").addEventListener("click", async () => {
  const r = await api("/api/push/test", { method: "POST" });
  toast(r.sent === 1 ? "Sent. Check your notifications." : `Sent to ${r.sent} devices.`);
});

async function checkReminders() {
  // Firebase handles reminders server-side when push is active
  if (pushActive || !("Notification" in window) || Notification.permission !== "granted") return;
  const tasks = await api("/api/tasks");
  const sent = JSON.parse(localStorage.getItem("peer-notified") || "{}");
  const now = Date.now();
  for (const t of tasks.filter((t) => !t.done)) {
    const left = new Date(t.due_at).getTime() - now;
    for (const [key, win, label] of [["24h", 24 * 3600e3, "in 24 hours"], ["1h", 3600e3, "within the hour"]]) {
      const id = `${t.id}-${key}`;
      if (left > 0 && left <= win && !sent[id]) {
        new Notification(t.title, { body: `Due ${label} (${whenDue(t.due_at)}).`, icon: "/static/icon.svg" });
        sent[id] = 1;
      }
    }
  }
  localStorage.setItem("peer-notified", JSON.stringify(sent));
}

// ------------------------------------------------------------ focus timer
const timer = { left: 25 * 60, total: 25 * 60, id: null, distractions: 0, phase: "ready", startedAt: null };

function renderTimer() {
  const m = Math.floor(timer.left / 60), s = timer.left % 60;
  $("#timer").textContent = `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  $("#timer").classList.toggle("running", timer.phase === "focus");
  $("#distraction-count").textContent = timer.distractions;
  $("#timer-phase").textContent = {
    ready: "Ready when you are",
    focus: "Heads down. Just this one thing.",
    break: "Break. Stand up, get some water, look out of a window.",
  }[timer.phase];
  document.title = timer.phase === "ready" ? "Peer · your study assistant" : `${$("#timer").textContent} · ${timer.phase === "focus" ? "focusing" : "break"}`;
}

function tick() {
  timer.left -= 1;
  if (timer.left <= 0) {
    clearInterval(timer.id); timer.id = null;
    if (timer.phase === "focus") {
      saveSession(Math.round(timer.total / 60));
      timer.phase = "break";
      timer.left = timer.total >= 50 * 60 ? 10 * 60 : 5 * 60;
      notify("That's a session done.", "Take five minutes away from the screen.");
      timer.id = setInterval(tick, 1000);
    } else {
      timer.phase = "ready";
      timer.left = timer.total;
      notify("Break's over.", "Another round, or call it a day?");
    }
  }
  renderTimer();
}

function notify(title, body) {
  toast(title);
  if ("Notification" in window && Notification.permission === "granted") new Notification(title, { body });
}

async function saveSession(minutes) {
  if (minutes < 1) return;
  await api("/api/sessions", { method: "POST", body: { minutes, subject: $("#timer-subject").value, distractions: timer.distractions } });
  timer.distractions = 0;
  loadDashboard();
}

$("#timer-start").addEventListener("click", () => {
  if (timer.id) return;
  if (timer.phase === "ready") {
    timer.total = timer.left = +$("#timer-length").value * 60;
    timer.phase = "focus";
    timer.distractions = 0;
  }
  timer.id = setInterval(tick, 1000);
  renderTimer();
});
$("#timer-stop").addEventListener("click", async () => {
  if (timer.phase === "focus") {
    const done = Math.floor((timer.total - timer.left) / 60);
    await saveSession(done);
    toast(done >= 1 ? `Saved ${done} ${done === 1 ? "minute" : "minutes"}.` : "Under a minute, so I didn't save that one.");
  }
  clearInterval(timer.id); timer.id = null;
  timer.phase = "ready";
  timer.left = +$("#timer-length").value * 60;
  renderTimer();
});
$("#timer-length").addEventListener("change", () => { if (timer.phase === "ready") { timer.left = +$("#timer-length").value * 60; renderTimer(); } });
$("#distraction-btn").addEventListener("click", () => {
  if (timer.phase !== "focus") return toast("Start the timer first.");
  timer.distractions += 1;
  renderTimer();
  toast("Noted. Whatever it was can wait for the break.");
});

$("#screen-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const st = await api("/api/screen-time", { method: "POST", body: formData(e.target) });
  e.target.reset();
  const last = st.days[st.days.length - 1];
  toast(last && last.leisure_minutes > st.limit ? "Saved. A bit over, so maybe a screen-free hour tonight." : "Saved. That's a healthy amount.");
  loadDashboard();
});

// ------------------------------------------------------------ progress
async function loadProgress() {
  const d = await loadDashboard();
  const avg = d.performance.length ? Math.round(d.performance.reduce((a, s) => a + s.average, 0) / d.performance.length) : "–";
  $("#kpis").innerHTML = statTiles([
    [d.activity.active_days + " of 7", "days you showed up"],
    [d.focus.minutes, "minutes studied"],
    [`${avg}${avg === "–" ? "" : "%"}`, "average mark"],
    [d.tasks.completion_rate == null ? "–" : `${d.tasks.completion_rate}%`, "of tasks finished (30 days)"],
  ]);

  const R = d.risk;
  const HEADLINE = { low: "You're on track.", moderate: "A few things are slipping.", high: "This week needs some attention." };
  $("#risk").innerHTML = `<p class="risk-level ${R.level}">${HEADLINE[R.level]} <span class="mark">${R.level} risk</span></p>` +
    (R.factors.length ? R.factors.map((f) => `<div class="factor"><b>${esc(f.label)}</b><span class="muted">${esc(f.evidence)}</span></div>`).join("")
      : '<p class="muted">Nothing worrying in the numbers. Keep doing what you\'re doing.</p>');
  $("#interventions").innerHTML = d.interventions.map((i) => `<li><div><b>${esc(i.title)}.</b> ${esc(i.text)}<br><small>Why: ${esc(i.reason.toLowerCase())}</small></div>
      <button data-go="${i.target}">Open</button></li>`).join("") || '<li class="empty">Nothing urgent. If you want a challenge, set yourself a stretch goal in Plan.</li>';

  const E = d.engagement;
  const verdict = E.score >= 70 ? "A strong week." : E.score >= 40 ? "Not bad. There's room to push." : "A quiet week so far.";
  $("#engagement").innerHTML = `<div class="big-score">${E.score}<small> out of 100 · ${verdict}</small></div>` + Object.entries(E.parts).map(([k, v]) =>
    `<div class="meter-row"><span>${esc(k)}</span><div class="meter" role="meter" aria-valuenow="${v}" aria-valuemax="${E.max[k]}" aria-label="${esc(k)}"><span style="width:${(100 * v) / E.max[k]}%"></span></div><span class="num">${v}/${E.max[k]}</span></div>`).join("") +
    (d.activity.peak_hour == null ? "" : `<p class="hint">You tend to get most done around ${hourLabel(d.activity.peak_hour)}.</p>`);

  const target = (await api("/api/profile")).daily_study_target;
  barChart($("#study-chart"), d.activity.daily_study.map((x) => ({ label: fmtWeekday(x.day), value: x.minutes, tip: `${fmtDay(x.day)}: ${x.minutes} minutes` })),
    { target, targetLabel: `your goal, ${target} min`, unit: "min", empty: "Nothing logged this week. Run a focus session and it'll show up here." });
  barChart($("#subject-chart"), d.performance.slice().sort((a, b) => a.subject.localeCompare(b.subject)).map((s) => ({
    label: s.subject, value: s.average, tip: `${s.subject}: ${s.average}% across ${s.count} ${s.count === 1 ? "test" : "tests"}` + (s.trend != null ? `, ${s.trend >= 0 ? "up" : "down"} ${Math.abs(s.trend)} on the last one` : ""),
  })), { max: 100, unit: "%", empty: "Add a few marks below and your subjects will appear here." });

  const rowsHtml = (await api("/api/assessments")).map((a) => `<tr><td>${fmtDay(a.taken_at)}</td><td>${esc(a.subject)}</td><td>${esc(a.title)}</td>
    <td class="num">${+a.score} / ${+a.max_score} <span class="muted">(${Math.round((100 * a.score) / a.max_score)}%)</span></td><td><button class="icon-btn" data-del-a="${a.id}" aria-label="Delete">remove</button></td></tr>`).join("");
  $("#assess-table").innerHTML = rowsHtml || '<tr><td colspan="5" class="muted">No marks yet.</td></tr>';
}

$("#interventions").addEventListener("click", (e) => { if (e.target.dataset.go) showTab(e.target.dataset.go); });
$("#assess-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/assessments", { method: "POST", body: formData(e.target) });
  e.target.reset();
  $("[name=max_score]", e.target).value = 100;
  loadProgress();
});
$("#assess-table").addEventListener("click", async (e) => {
  if (e.target.dataset.delA) { await api(`/api/assessments/${e.target.dataset.delA}`, { method: "DELETE" }); loadProgress(); }
});

// Single-series vertical bar chart (SVG) with hover tooltips.
function barChart(el, data, { max, target, targetLabel, unit = "", empty = "No data yet." } = {}) {
  if (!data.length || data.every((d) => !d.value)) { el.innerHTML = `<p class="muted">${empty}</p>`; return; }
  const W = 520, H = 220, L = 36, B = 28, T = 14, R = 8;
  const top = max || niceMax(Math.max(...data.map((d) => d.value), target || 0));
  const y = (v) => T + (H - T - B) * (1 - v / top);
  const slot = (W - L - R) / data.length;
  const bw = Math.min(44, slot * 0.6);
  const ticks = [0, top / 2, top];
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(data.map((d) => `${d.label} ${d.value}${unit}`).join(", "))}">`;
  svg += ticks.map((t) => `<g class="axis"><line class="gridline" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${Math.round(t)}</text></g>`).join("");
  data.forEach((d, i) => {
    const x = L + slot * i + (slot - bw) / 2;
    const h = Math.max(0, y(0) - y(d.value));
    const r = Math.min(4, h / 2);
    // rounded top, square base
    const path = h > 0 ? `M${x},${y(0)} V${y(d.value) + r} Q${x},${y(d.value)} ${x + r},${y(d.value)} H${x + bw - r} Q${x + bw},${y(d.value)} ${x + bw},${y(d.value) + r} V${y(0)} Z` : "";
    svg += `<rect class="hit" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}" fill="transparent" data-tip="${esc(d.tip)}"/>`;
    if (path) svg += `<path class="bar" d="${path}" pointer-events="none"/>`;
    svg += `<text class="lbl" x="${x + bw / 2}" y="${H - 8}" text-anchor="middle">${esc(d.label.length > 11 ? d.label.slice(0, 10) + "…" : d.label)}</text>`;
  });
  if (target) svg += `<line class="target" x1="${L}" x2="${W - R}" y1="${y(target)}" y2="${y(target)}"/><text class="lbl" x="${W - R}" y="${y(target) - 4}" text-anchor="end">${esc(targetLabel)}</text>`;
  svg += "</svg>";
  el.innerHTML = svg;
}
const niceMax = (v) => { if (v <= 0) return 10; const p = 10 ** Math.floor(Math.log10(v)); return Math.ceil(v / p) * p; };

// shared tooltip
document.addEventListener("mousemove", (e) => {
  const tip = $("#tooltip");
  const t = e.target.closest("[data-tip]");
  if (!t) { tip.hidden = true; return; }
  tip.textContent = t.dataset.tip;
  tip.hidden = false;
  tip.style.left = Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 8) + "px";
  tip.style.top = e.clientY - tip.offsetHeight - 10 + "px";
});

// ------------------------------------------------------------ discussions
let currentDisc = null;

async function loadDiscussions() {
  const list = await api("/api/discussions");
  $("#disc-list").innerHTML = list.map((d) => `<li data-id="${d.id}" class="${d.id === currentDisc ? "active" : ""}">${esc(d.topic)}
    <small>${esc(d.subject || "General")} · ${d.post_count ? `${d.post_count} ${d.post_count === 1 ? "reply" : "replies"}` : "no replies yet"}</small></li>`).join("") || '<li class="muted">No threads yet. Start one above.</li>';
  if (!currentDisc && list.length) currentDisc = list[0].id;  // open the most recent thread
  if (currentDisc) openDiscussion(currentDisc);
}

async function openDiscussion(id) {
  currentDisc = id;
  $$("#disc-list li").forEach((li) => li.classList.toggle("active", +li.dataset.id === id));
  const d = await api(`/api/discussions/${id}`);
  const who = (p) => p.is_bot ? "Peer" : p.user_id === ME.user.id ? "You" : p.author;
  $("#thread").innerHTML = `<div class="panel-head"><h2>${esc(d.topic)}</h2><button id="facilitate-btn" title="Peer posts a reply that keeps the thread moving">Ask Peer to chime in</button></div>
    <p class="hint" style="margin-top:0">${esc(d.subject || "General")} · ${d.posts.length} ${d.posts.length === 1 ? "reply" : "replies"}</p>
    ${d.posts.map((p) => `<div class="post ${p.is_bot ? "bot" : ""}"><div class="who"><b>${esc(who(p))}</b> · ${fmtDate(p.created_at)}</div><div class="md">${md(p.content)}</div></div>`).join("") || '<p class="muted">No replies yet. Someone has to go first.</p>'}
    <form class="post-form" id="post-form">
      <textarea name="content" rows="2" placeholder="Your answer, a half-formed idea, or another question…" required></textarea>
      <button class="primary">Reply as ${esc(ME.user.name.split(" ")[0])}</button>
    </form>`;
  $("#post-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api(`/api/discussions/${id}/posts`, { method: "POST", body: formData(e.target) });
    loadDiscussions();
  });
  $("#facilitate-btn").addEventListener("click", async (e) => {
    e.target.disabled = true;
    e.target.textContent = "Reading the thread…";
    await api(`/api/discussions/${id}/facilitate`, { method: "POST" });
    loadDiscussions();
    loadStatus();
  });
}

$("#disc-list").addEventListener("click", (e) => { const li = e.target.closest("li[data-id]"); if (li) openDiscussion(+li.dataset.id); });
$("#disc-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const d = await api("/api/discussions", { method: "POST", body: formData(e.target) });
  e.target.reset();
  currentDisc = d.id;
  loadDiscussions();
});

// ------------------------------------------------------------ resources
async function loadResources(subject = "") {
  const res = await api(`/api/resources${subject ? "?subject=" + encodeURIComponent(subject) : ""}`);
  const FMT = { visual: "video", reading: "reading", practice: "practice" };
  $("#resources").innerHTML = res.map((r) => `<div class="res"><h3>${esc(r.subject)}</h3><ul>${r.links.map((l) =>
    `<li><a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.title)}</a><span class="fmt">${FMT[l.format] || l.format}</span></li>`).join("")}</ul></div>`).join("");
}
$("#res-form").addEventListener("submit", (e) => { e.preventDefault(); loadResources(formData(e.target).subject); });

// ------------------------------------------------------------ profile
async function loadProfile() {
  const p = await api("/api/profile");
  const f = $("#profile-form");
  for (const [k, v] of Object.entries(p)) if (f.elements[k]) f.elements[k].value = v ?? "";
  const h = new Date().getHours();
  const part = h < 5 ? "Still up" : h < 12 ? "Morning" : h < 17 ? "Afternoon" : "Evening";
  const name = p.name && p.name !== "Student" ? `, ${p.name.split(" ")[0]}` : "";
  $("#greeting").textContent = `${part}${name}.`;
  return p;
}
$("#profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const p = await api("/api/profile", { method: "POST", body: formData(e.target) });
  ME.user.name = p.name;
  $("#me-name").textContent = p.name;
  toast("Saved. Thanks, that helps.");
});
$("#password-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/auth/password", { method: "POST", body: formData(e.target) });
  e.target.reset();
  toast("Password changed.");
});

// ------------------------------------------------------------ teacher: class roster
const RISK_WORD = { low: "on track", moderate: "keep an eye", high: "needs a word" };

function lastSeen(iso) {
  if (!iso) return "never signed in";
  const days = Math.floor((Date.now() - new Date(iso)) / 864e5);
  if (days === 0) return "today";
  if (days === 1) return "yesterday";
  return `${days} days ago`;
}

async function loadRoster() {
  renderMyClasses();
  if (!ME.cls) {
    $("#class-title").textContent = "No class yet";
    $("#roster").innerHTML = '<tr><td colspan="8" class="muted">Start a class or join a colleague\'s below.</td></tr>';
    return;
  }
  $("#class-title").textContent = ME.cls.name;
  const others = ME.cls.teachers.filter((n) => n !== ME.user.name);
  $("#class-teachers").textContent = (others.length ? `You teach this class with ${others.join(", ")}. ` : "")
    + "Who's keeping up and who might need a word. You see activity and risk signals, never students' private chats.";
  $("#class-code").textContent = ME.cls.code || "";
  $("#teacher-code").textContent = ME.cls.teacher_code || "";
  const list = await api("/api/teacher/roster");
  const worried = list.filter((s) => s.risk.level !== "low").length;
  $("#roster-count").textContent = `${list.length} ${list.length === 1 ? "student" : "students"}` + (worried ? `, ${worried} to keep an eye on` : "");
  $("#roster").innerHTML = list.map((s) => `
    <tr class="risk-${s.risk.level}" title="${esc(s.risk.factors.map((f) => f.label + ": " + f.evidence).join("\n") || "No warning signs")}">
      <td><b>${esc(s.name)}</b>${s.risk.factors.length ? `<div class="why">${esc(s.risk.factors.slice(0, 2).map((f) => f.label.toLowerCase()).join(", "))}</div>` : ""}</td>
      <td><span class="risk-pill ${s.risk.level}">${RISK_WORD[s.risk.level]}</span></td>
      <td class="num">${s.engagement}</td>
      <td class="num">${s.study_minutes} min</td>
      <td class="num">${s.average_mine == null ? "–" : s.average_mine + "%"}</td>
      <td class="num muted">${s.average == null ? "–" : s.average + "%"}</td>
      <td class="num">${s.overdue || "–"}</td>
      <td>${lastSeen(s.last_seen_at)}</td>
    </tr>`).join("") || `<tr><td colspan="8" class="muted">No students yet. Share the code above and they'll appear here as they join.</td></tr>`;
}

function renderMyClasses() {
  $("#my-classes").innerHTML = (ME.classes || []).map((c) => `
    <li class="${ME.cls && c.id === ME.cls.id ? "current" : ""}">
      <span><b>${esc(c.name)}</b> <span class="muted">· ${c.students} ${c.students === 1 ? "student" : "students"}</span></span>
      ${ME.cls && c.id === ME.cls.id ? '<span class="muted">viewing now</span>' : `<button data-switch="${c.id}">Open</button>`}
    </li>`).join("") || '<li class="muted">You\'re not in any class yet.</li>';
}
$("#my-classes").addEventListener("click", async (e) => {
  const id = e.target.dataset.switch;
  if (!id) return;
  await api(`/api/teacher/classes/${id}/switch`, { method: "POST" });
  location.hash = "#class";
  location.reload();
});
$("#new-class-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const { code } = await api("/api/teacher/classes", { method: "POST", body: formData(e.target) });
  sessionStorage.setItem("peer-new-class-code", code);
  location.hash = "#class";
  location.reload();
});
$("#join-class-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await api("/api/teacher/classes/join", { method: "POST", body: formData(e.target) });
  sessionStorage.setItem("peer-joined-class", r.name);
  location.hash = "#class";
  location.reload();
});

const joinLink = () => `${location.origin}/login?code=${ME.cls.code}`;
$("#copy-link-btn").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(joinLink()); toast("Link copied. Paste it into your class group."); }
  catch { prompt("Copy this link:", joinLink()); }
});
$("#new-code-btn").addEventListener("click", async () => {
  if (!confirm("Make a new code? The current one will stop working for anyone who hasn't joined yet.")) return;
  const { code } = await api("/api/class/new-code", { method: "POST" });
  ME.cls.code = code;
  $("#class-code").textContent = code;
});

// ------------------------------------------------------------ teacher: homework
async function loadHomework() {
  const { items, students } = await api("/api/teacher/homework");
  const now = Date.now();
  $("#homework-list").innerHTML = items.map((t) => {
    const past = new Date(t.due_at) < now;
    const by = t.mine ? "" : t.posted_by_role === "teacher"
      ? ` <span class="from teacher">from ${esc(t.posted_by_name)}</span>`
      : ` <span class="from">shared by ${esc(t.posted_by_name || "a student")}</span>`;
    const pending = t.kind !== "event" && t.pending_names.length
      ? `<details><summary>${t.pending_names.length} still to finish</summary><p class="muted">${esc(t.pending_names.join(", "))}</p></details>` : "";
    return `<li class="${past ? "past" : ""}"><div class="t-main">
        <div class="t-title">${esc(t.title)}${by}</div>
        <div class="t-meta">${esc(t.subject || t.kind)} · ${whenDue(t.due_at)}${t.kind !== "event" ? ` · <b>${t.done_names.length} of ${students}</b> done` : ""}</div>
        ${t.details ? `<div class="t-details">${esc(t.details)}</div>` : ""}${pending}</div>
      ${t.can_remove ? `<button class="icon-btn" data-del="c${t.id}" title="Remove for everyone">remove</button>` : ""}</li>`;
  }).join("") || '<li class="muted">Nothing posted yet.</li>';
}
$("#homework-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/class/homework", { method: "POST", body: formData(e.target) });
  e.target.reset();
  toast("Posted. It's on everyone's Plan page now.");
  loadHomework();
});
$("#homework-list").addEventListener("click", async (e) => {
  const key = e.target.dataset.del;
  if (!key || !confirm("Remove this for the whole class?")) return;
  await api(`/api/tasks/${key}`, { method: "DELETE" });
  loadHomework();
});

// ------------------------------------------------------------ boot
(async function boot() {
  $("#today-date").textContent = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
  ME = await api("/api/me");
  applyRole();
  renderSubjects();
  renderTimer();
  const loads = [loadStatus(), loadProfile()];
  if (!isTeacher()) loads.push(loadChat(), loadDashboard(true));
  await Promise.all(loads);
  showTab(location.hash.slice(1) || (isTeacher() ? "class" : "chat"));
  const newCode = sessionStorage.getItem("peer-new-class-code");
  if (newCode) {
    sessionStorage.removeItem("peer-new-class-code");
    toast(`Your class is ready. Students join with the code ${newCode}.`);
  }
  const joined = sessionStorage.getItem("peer-joined-class");
  if (joined) {
    sessionStorage.removeItem("peer-joined-class");
    toast(`You've joined ${joined}. Add the subjects you teach there below.`);
  }
  try { await setupPush(false); } catch (e) { console.warn("push", e); }  // refresh token if already allowed
  if (!isTeacher()) {
    checkReminders();
    setInterval(checkReminders, 60e3);
    setInterval(loadDashboard, 5 * 60e3);
  }
})();
