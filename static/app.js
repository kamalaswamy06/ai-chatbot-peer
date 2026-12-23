"use strict";

// ------------------------------------------------------------ helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// Signed out: back to this person's own sign-in page (students and teachers each have one).
// The role is remembered, so an app opened from the Home Screen after the session ran out lands on the right page.
function signInPage() {
  let role = ME && ME.user ? ME.user.role : null;
  try { role = role || localStorage.getItem("peer-role"); } catch {}
  return role === "student" || role === "teacher" ? `/login/${role}` : "/login";
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { location.href = signInPage(); throw new Error("signed out"); }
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
  toast._t = setTimeout(() => t.classList.remove("show"), Math.max(2800, text.length * 55));  // longer messages stay up longer
}

// Peer's note to a student: a greeting and motivational line on opening Peer, praise when work goes in on
// time, kind words when it's late, and new tasks with study material. Stays a little longer than a toast;
// hovering keeps it up. {queue: true} waits for the note on screen to close first.
const noteQueue = [];
function peerNote(m, { queue = false } = {}) {
  const box = $("#peer-note");
  if (queue && box.classList.contains("show")) { noteQueue.push(m); return; }
  $(".pn-title", box).textContent = m.title || "";
  $(".pn-quote", box).textContent = m.quote || "";
  if (m.quote) peerNote.lastQuote = m.quote;
  $(".pn-quote", box).hidden = !m.quote;
  $(".pn-body", box).textContent = m.body || "";
  $(".pn-body", box).hidden = !m.body;
  const links = m.links || [];
  $(".pn-links", box).innerHTML = links.map((l) =>
    `<li><a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.title)}</a><span>${esc(l.site)}</span></li>`).join("");
  $(".pn-links", box).hidden = $(".pn-links-label", box).hidden = !links.length;
  const help = $(".pn-help", box);
  help.hidden = !m.task || m.task.kind === "event";
  help.textContent = m.task && m.task.kind === "exam" ? "Help me prepare" : "Help me write it";
  box._task = m.task || null;
  const link = $(".pn-link", box);
  link.hidden = !m.url || location.hash.startsWith("#planner");
  if (m.url) link.href = m.url;
  box.dataset.tone = m.tone || "";
  $("#toast").classList.remove("show");
  box.classList.add("show");
  const chars = `${m.title} ${m.quote || ""} ${m.body || ""}`.length;
  clearTimeout(peerNote._t);
  peerNote._t = setTimeout(hideNote, links.length ? 25000 : Math.max(8000, chars * 70));  // longer notes stay up longer
}
function hideNote() {
  clearTimeout(peerNote._t);
  $("#peer-note").classList.remove("show");
  if (noteQueue.length) setTimeout(() => peerNote(noteQueue.shift()), 450);
}
$("#peer-note .pn-close").addEventListener("click", hideNote);
$("#peer-note .pn-link").addEventListener("click", hideNote);
$("#peer-note .pn-help").addEventListener("click", () => { const t = $("#peer-note")._task; hideNote(); if (t) helpWith(t); });
$("#peer-note").addEventListener("mouseenter", () => clearTimeout(peerNote._t));
$("#peer-note").addEventListener("mouseleave", () => { peerNote._t = setTimeout(hideNote, 3000); });
addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#peer-note").classList.contains("show")) hideNote(); });
// iPhone: swipe the note up to put it away, like a notification banner. It follows the finger;
// pulled down, it rubber-bands. Let go most of the way up (or flick) and it's gone; otherwise it settles back.
(function swipeAway(box) {
  let s = null;
  box.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" || e.button !== 0 || !box.classList.contains("show") || e.target.closest("a, button")) return;
    s = { id: e.pointerId, y0: e.clientY, on: false, d: 0, last: [e.timeStamp, e.clientY], prev: [e.timeStamp, e.clientY] };
  });
  box.addEventListener("pointermove", (e) => {
    if (!s || e.pointerId !== s.id) return;
    if (!s.on) {
      if (Math.abs(e.clientY - s.y0) < 10) return;
      s.on = true;
      s.y0 = e.clientY;
      box.setPointerCapture(e.pointerId);
      box.style.transition = "none";
      clearTimeout(peerNote._t);
    }
    const d = e.clientY - s.y0, h = box.offsetHeight;
    s.d = d;
    s.prev = s.last;
    s.last = [e.timeStamp, e.clientY];
    box.style.transform = `translateY(${d <= 0 ? d : (1 - 1 / (d * 0.55 / h + 1)) * h}px)`;
  });
  const end = (e) => {
    if (!s || e.pointerId !== s.id) return;
    const st = s;
    s = null;
    if (!st.on) return;
    const v = st.last[0] > st.prev[0] ? (st.last[1] - st.prev[1]) / (st.last[0] - st.prev[0]) : 0;  // px per ms, negative is up
    box.style.transform = box.style.transition = "";
    if (e.type !== "pointercancel" && (v < -0.4 || st.d < -box.offsetHeight * 0.3)) hideNote();
    else peerNote._t = setTimeout(hideNote, 4000);
  };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
})($("#peer-note"));

// Each time a student opens Peer (not on a quick reload), and when they come back after a long break
async function welcomeNote(backSeconds) {
  const last = +localStorage.getItem("peer-welcome-at") || 0;
  if (!backSeconds && Date.now() - last < 3 * 60e3) return;
  localStorage.setItem("peer-welcome-at", Date.now());
  const { message } = await api(`/api/welcome${backSeconds ? `?back=${backSeconds}` : ""}`);
  if (message) peerNote(message);
  return message;
}

// A teacher has set something new: tell the student once (with study material and help to start). If Peer is
// in the background and Firebase push isn't on (it would already have told them), a system notification too.
async function checkNewTasks() {
  if (!ME || isTeacher()) return;
  const { items } = await api("/api/tasks/new");
  for (const m of items) {
    peerNote(m, { queue: true });
    if (document.hidden && !pushActive) systemNote(m.title, { body: m.body, tag: `task-${m.task.key}`, url: "/#planner" });
  }
  if (items.length) { loadDashboard(); if ($("#tab-planner").classList.contains("active")) loadTasks(); }
}

// "Help me write it": Peer (Groq) helps with the assignment in Chat: what to cover, how to structure it,
// where to start. As in all of Peer's chats, it guides the student to write it themselves.
function helpPrompt(t) {
  const paper = t.subject ? ` (${t.subject})` : "";
  const due = whenDue(t.due_at);
  const when = due.startsWith("was due") ? `, which ${due}` : `, ${t.kind === "exam" ? "on" : "due"} ${due}`;
  const details = (t.details || "").trim();
  const notes = details ? ` My teacher's notes: ${details}${/[.!?]$/.test(details) ? "" : "."}` : "";
  if (t.kind === "exam") return `Help me prepare for my test “${t.title}”${paper}${when}.${notes} What should I revise first, and how should I plan it?`;
  return `Help me write my ${t.kind === "project" ? "project" : "assignment"} “${t.title}”${paper}${when}.${notes} What should it cover, how should I structure it, and where should I start?`;
}
function helpWith(t) {
  showTab("chat");
  sendChat(helpPrompt(t));
}
function checkDraft(t, draft) {
  showTab("chat");
  sendChat(`Here's my draft for “${t.title}”${t.subject ? ` (${t.subject})` : ""}. Tell me what's good, what's missing and what I could improve, without rewriting it for me:\n\n${draft.slice(0, 6000)}`);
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

// Teachers' main tabs have sub-tabs: #class/invite, #tasks/review, ...
const SUB_DEFAULT = { class: () => (ME && ME.cls ? "classes" : "create"), tasks: () => "subjects" };
const SUB_LOADERS = { "tasks/subjects": () => loadHandled(), "tasks/create": () => fillCreatePapers(), "tasks/track": () => loadHomework(),
                      "tasks/review": () => loadMarks(), "tasks/consolidated": () => loadConsolidated() };
const currentSub = {};

function showSub(tab, sub) {
  const section = $(`#tab-${tab}`);
  if (!sub || !$(`.subtabs button[data-sub="${sub}"]`, section)) sub = SUB_DEFAULT[tab]();
  currentSub[tab] = sub;
  $$(".subtabs button", section).forEach((b) => {
    b.classList.toggle("active", b.dataset.sub === sub);
    b.setAttribute("aria-selected", b.dataset.sub === sub);
  });
  $$(".subpanel", section).forEach((p) => p.classList.toggle("active", p.dataset.sub === sub));
  (SUB_LOADERS[`${tab}/${sub}`] || (() => {}))();
  history.replaceState(null, "", `#${tab}/${sub}`);
}

$$(".subtabs").forEach((nav) => nav.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-sub]");
  if (b) showSub(nav.closest(".tab").id.replace("tab-", ""), b.dataset.sub);
}));

function showTab(name, sub) {
  if (name && name.includes("/")) [name, sub] = name.split("/");
  const btn = $(`.tabs button[data-tab="${name}"]`);
  if (!btn || btn.hidden) name = isTeacher() ? "class" : "chat";
  $$(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${name}`));
  syncPhoneChrome(name);
  if (!$("#join-card").hidden) $(`#tab-${name} .page-head`)?.after($("#join-card"));  // not in a class: under the page title
  ({ planner: loadTasks, focus: () => { loadDashboard(); loadScreen(); }, progress: loadProgress, discuss: loadDiscussions, resources: () => { loadStudentMaterials(); loadResources(); },
     profile: loadProfile, chat: () => { loadDashboard(); loadDashMaterials(); }, class: loadRoster, material: loadMaterialTab }[name] || (() => {}))();
  if (SUB_DEFAULT[name]) showSub(name, sub || currentSub[name]);
  else history.replaceState(null, "", `#${name}`);
}

// ------------------------------------------------------------ teacher: Tasks / Homework → Subjects handled (every paper, class by class)
async function loadHandled(data) {
  data = data || await api("/api/teacher/subjects");
  const classes = data.classes;
  $("#handled-summary").textContent = data.total
    ? `You handle ${data.total} ${data.total === 1 ? "paper" : "papers"} in ${classes.length} ${classes.length === 1 ? "class" : "classes"}.`
    : "You don't handle any papers yet. Add the ones you teach below.";
  $("#handled-list").innerHTML = classes.map((c) => `
    <div class="panel handled-class">
      <div class="panel-head">
        <h2>${esc(c.name)}</h2>
        <span class="muted">${c.students} ${c.students === 1 ? "student" : "students"}${c.current ? " · viewing now" : ""}</span>
      </div>
      <ul class="subject-chips handled-papers">${c.papers.map((p) => `
        <li class="mine"><span>${esc(p.name)}${p.code ? ` <small class="muted">${esc(p.code)}</small>` : ""}</span>
          <span class="who">${p.tasks} ${p.tasks === 1 ? "task" : "tasks"} posted</span>
          <button class="chip-action" data-create="${esc(p.name)}" data-class-id="${c.id}">Create task</button>
          <button class="icon-btn" data-drop="${p.id}" data-name="${esc(p.name)}" data-class="${esc(c.name)}" aria-label="Stop handling ${esc(p.name)}" title="Remove">×</button></li>`).join("")
        || '<li class="empty">No papers of yours in this class yet.</li>'}</ul>
      ${c.others.length ? `<p class="hint handled-others">Also in this class: ${c.others.map((o) => `${esc(o.name)} <span class="muted">(${esc(o.teacher || "no teacher")})</span>`).join(", ")}</p>` : ""}
      ${c.suggest.length ? `<div class="preset-chips">${c.suggest.map((p) => `<button class="preset-chip" data-take="${esc(p.title)}" data-class-id="${c.id}" title="${esc(p.code)}">+ ${esc(p.title)}</button>`).join("")}</div>` : ""}
      <form class="inline handled-add" data-class-id="${c.id}"><input name="names" maxlength="60" placeholder="Add a subject you teach here" aria-label="New subject for ${esc(c.name)}" required><button class="primary">Add</button></form>
    </div>`).join("") || '<div class="panel"><p class="muted" style="margin:0">You have no classes yet. Start one under Class → Create Class.</p></div>';
}

async function changedHandled(data, message) {
  loadHandled(data);
  ME = await api("/api/me");  // the paper dropdowns of the class being viewed may have changed
  renderSubjects();
  if (message) toast(message);
}

// Create Task's Paper list: only the papers the teacher handles, in all their classes, grouped by class.
// A choice is "classId|paper"; the task goes to that paper's class.
let pendingPaper = null;
async function fillCreatePapers() {
  const sel = $("#hw-paper");
  const keep = pendingPaper || sel.value;
  pendingPaper = null;
  const { classes } = await api("/api/teacher/subjects");
  const here = ME.cls ? ME.cls.id : null;
  const ordered = [...classes].sort((a, b) => (b.id === here) - (a.id === here)).filter((c) => c.papers.length);  // the class being viewed first
  sel.innerHTML = ordered.map((c) => `<optgroup label="${esc(c.name)}">${c.papers.map((p) =>
      `<option value="${c.id}|${esc(p.name)}">${esc(p.name)}</option>`).join("")}</optgroup>`).join("")
    || '<option value="" disabled selected>Add the papers you handle under Subjects handled first</option>';
  const values = [...sel.options].map((o) => o.value).filter(Boolean);
  sel.value = values.includes(keep) ? keep : values[0] || "";
}

// Create task (on Subjects handled): open Create Task with that paper chosen
function openCreateTask(paper, classId = ME.cls && ME.cls.id) {
  pendingPaper = `${classId}|${paper}`;
  showSub("tasks", "create");
  $('#homework-form [name="title"]').focus();
}

$("#handled-list").addEventListener("click", async (e) => {
  const create = e.target.closest("[data-create]");
  if (create) return openCreateTask(create.dataset.create, +create.dataset.classId);
  const take = e.target.closest("[data-take]");
  if (take) {
    const data = await api("/api/teacher/subjects", { method: "POST", body: { class_id: take.dataset.classId, names: take.dataset.take } });
    return changedHandled(data, `${take.dataset.take} added. You handle it now.`);
  }
  const drop = e.target.closest("[data-drop]");
  if (drop) {
    if (!confirm(`Stop handling ${drop.dataset.name} in ${drop.dataset.class}? Homework and marks already saved under it stay as they are.`)) return;
    const data = await api(`/api/teacher/subjects/${drop.dataset.drop}`, { method: "DELETE" });
    changedHandled(data, `${drop.dataset.name} removed from ${drop.dataset.class}.`);
  }
});
$("#handled-list").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = await api("/api/teacher/subjects", { method: "POST", body: { class_id: e.target.dataset.classId, names: e.target.names.value } });
  changedHandled(data, "Added. You handle it now.");
});

// ------------------------------------------------------------ class subjects: the paper dropdowns everywhere
function renderSubjects() {
  const subjects = (ME.cls && ME.cls.subjects) || [];
  const names = subjects.map((s) => s.name);
  const mine = subjects.filter((s) => s.mine).map((s) => s.name);
  $$("select[data-subjects]").forEach((sel) => {
    const keep = sel.value;
    const mode = sel.dataset.subjects;  // optional | required | mine | mine-required (teacher's own papers)
    const list = mode.startsWith("mine") ? mine : names;
    const required = mode === "required" || mode === "mine-required";
    const first = !list.length
      ? `<option value="" disabled selected>${isTeacher() ? "Add your papers under Tasks / Homework → Subjects handled first" : "No subjects set by your teachers yet"}</option>`
      : required ? '<option value="" disabled selected>Pick a paper</option>' : '<option value="">No particular subject</option>';
    sel.innerHTML = first + list.map((n) => `<option>${esc(n)}</option>`).join("");
    if (list.includes(keep)) sel.value = keep;
  });
  $("#subject-list").innerHTML = names.map((n) => `<option value="${esc(n)}">`).join("");  // reading-list search hints
  $("#my-subjects").textContent = subjects.length
    ? subjects.map((s) => s.teacher_name ? `${s.name} (${s.teacher_name})` : s.name).join(", ")
    : "None yet. Your teachers will add them.";
}

function applyRole() {
  const role = ME.user.role;
  $$("[data-role]").forEach((el) => { el.hidden = el.dataset.role !== role; });
  let n = 0;
  $$(".tabs button").forEach((b) => { if (!b.hidden) b.querySelector(".n").textContent = String(++n).padStart(2, "0"); });
  $("#me-name").textContent = ME.user.name;
  $("#me-class").textContent = ME.cls && !isTeacher() ? ME.cls.name : "";
  $("#join-card").hidden = isTeacher() || !!ME.cls;  // a student whose class was deleted: join another with its code
  fillAccount();
  if (isTeacher()) {
    const options = (ME.classes || []).map((c) =>
      `<option value="${c.id}" ${ME.cls && c.id === ME.cls.id ? "selected" : ""}>${esc(c.name)}</option>`).join("");
    $$("#class-switch, #class-switch-m").forEach((sel) => { sel.innerHTML = options; });  // sidebar, and the iPhone navigation bar
    // Create Class: the teacher can't make a class they already have
    const have = new Set((ME.classes || []).map((c) => c.name));
    $$('#new-class-form select[name="name"] option').forEach((o) => {
      if (o.value === "" && o.textContent.startsWith("Choose")) return;  // the "Choose the class" placeholder
      const name = o.textContent.replace(/ · you have this$/, "");
      o.value = name;
      o.disabled = have.has(name);
      o.textContent = have.has(name) ? `${name} · you have this` : name;
    });
  }
}

$$("#class-switch, #class-switch-m").forEach((sel) => sel.addEventListener("change", async (e) => {
  await api(`/api/teacher/classes/${e.target.value}/switch`, { method: "POST" });
  location.hash = "#class/classes";
  location.reload();
}));

async function signOut() {
  const page = signInPage();
  await api("/api/auth/logout", { method: "POST" });
  location.href = page;
}
$$("#logout-btn, [data-logout]").forEach((b) => b.addEventListener("click", signOut));
$$(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

// name, initials and class: the iPhone avatar, the More sheet and the account rows in About you
function fillAccount() {
  const name = (ME.user.name || "").trim();
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => [...w][0]).join("").toUpperCase() || "?";
  const cls = isTeacher() ? (ME.cls ? `Teacher · viewing ${ME.cls.name}` : "Teacher") : (ME.cls ? ME.cls.name : "Student");
  $$("[data-initials]").forEach((el) => { el.textContent = initials; });
  $$("[data-me-name]").forEach((el) => { el.textContent = name; });
  $$("[data-me-class]").forEach((el) => { el.textContent = cls; });
}

// ------------------------------------------------------------ iPhone: navigation bar, tab bar, More sheet
const MORE_TABS = ["discuss", "resources", "profile"];  // students reach these from More
const reduceMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

function syncPhoneChrome(name) {
  const more = $("#tabbar [data-more]");
  $$("#tabbar [data-tab]").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  more.classList.toggle("active", !isTeacher() && MORE_TABS.includes(name));
  $$("#tabbar button, #more-sheet [data-tab]").forEach((b) => {
    const here = b.classList.contains("active") || b.dataset.tab === name;
    if (here) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
  navbarState();
}

// iOS: the navigation bar is clear over the large title; once the title scrolls under it,
// the bar turns to glass and shows the title small in the middle.
function navbarState() {
  const nav = $("#navbar"), h1 = $(".tab.active .page-head h1");
  if (!nav.offsetHeight || !h1) return;  // not on a phone
  const under = h1.getBoundingClientRect().bottom < nav.getBoundingClientRect().bottom;
  if (under) $("#nb-title").textContent = h1.textContent;
  nav.classList.toggle("scrolled", under);
}
let navbarFrame = 0;
addEventListener("scroll", () => {
  if (!navbarFrame) navbarFrame = requestAnimationFrame(() => { navbarFrame = 0; navbarState(); });
}, { passive: true });
addEventListener("resize", navbarState, { passive: true });

function goTab(name) {
  showTab(name);
  scrollTo({ top: 0, behavior: "instant" });
  navbarState();
}
$$("#tabbar [data-tab]").forEach((b) => b.addEventListener("click", () => {
  // tapping the tab you're on scrolls back to the top, as on iPhone
  if (b.classList.contains("active")) scrollTo({ top: 0, behavior: reduceMotion() ? "instant" : "smooth" });
  else goTab(b.dataset.tab);
}));
$("#nb-avatar").addEventListener("click", () => goTab("profile"));

// The More sheet: slides up on a spring; tap Done or outside, press Escape, or drag it down to close.
// It can be grabbed mid-animation, and it follows the finger 1:1 (rubber-banding if pulled up).
const sheet = $("#more-sheet"), backdrop = $("#more-backdrop");
let sheetOpener = null;
function openMore() {
  sheetOpener = document.activeElement;
  sheet.style.transform = sheet.style.transition = "";
  sheet.inert = false;
  sheet.classList.add("open");
  backdrop.classList.add("open");
  $(".shell").inert = $("#tabbar").inert = true;
  // scroll the list when it doesn't fit (a phone on its side); otherwise drag from anywhere
  sheet.style.touchAction = sheet.scrollHeight > sheet.clientHeight + 1 ? "pan-y" : "none";
  sheet.focus({ preventScroll: true });
}
function closeMore() {
  if (!sheet.classList.contains("open")) return;
  sheet.style.transform = sheet.style.transition = "";
  sheet.classList.remove("open");
  backdrop.classList.remove("open");
  sheet.inert = true;
  $(".shell").inert = $("#tabbar").inert = false;
  if (sheetOpener && sheetOpener.isConnected) sheetOpener.focus({ preventScroll: true });
}
$("#tabbar [data-more]").addEventListener("click", openMore);
$("[data-close]", sheet).addEventListener("click", closeMore);
backdrop.addEventListener("click", closeMore);
addEventListener("keydown", (e) => { if (e.key === "Escape" && sheet.classList.contains("open")) closeMore(); });
$$("[data-tab]", sheet).forEach((b) => b.addEventListener("click", () => { closeMore(); goTab(b.dataset.tab); }));

let drag = null;
sheet.addEventListener("pointerdown", (e) => {
  sheet.dragged = false;
  if (e.button !== 0 || !sheet.classList.contains("open")) return;
  drag = { id: e.pointerId, y0: e.clientY, dy: 0, active: false, samples: [[e.timeStamp, e.clientY]] };
});
sheet.addEventListener("pointermove", (e) => {
  if (!drag || e.pointerId !== drag.id) return;
  if (!drag.active) {
    if (Math.abs(e.clientY - drag.y0) < 10) return;  // still a tap
    drag.active = true;
    drag.y0 = e.clientY;  // track from here, so the sheet doesn't jump by the threshold
    sheet.setPointerCapture(e.pointerId);
    // pick it up where it is, even mid-animation
    const t = getComputedStyle(sheet).transform;
    const now = t && t !== "none" ? new DOMMatrix(t).m42 : 0;
    drag.base = now > 0 ? now : 0;
    sheet.style.transition = "none";
  }
  const h = sheet.offsetHeight, dy = drag.base + e.clientY - drag.y0;
  drag.dy = dy;
  const y = dy >= 0 ? dy : -(1 - 1 / (-dy * 0.55 / h + 1)) * h;  // pulled up: rubber band
  sheet.style.transform = `translateY(${y}px)`;
  drag.samples.push([e.timeStamp, e.clientY]);
  if (drag.samples.length > 5) drag.samples.shift();
});
function endDrag(e) {
  if (!drag || e.pointerId !== drag.id) return;
  const d = drag;
  drag = null;
  if (!d.active) return;
  sheet.dragged = true;  // not a tap on the row under the finger
  const [t0, y0] = d.samples[0], [t1, y1] = d.samples[d.samples.length - 1];
  const v = t1 > t0 ? (y1 - y0) / (t1 - t0) : 0;  // px per ms, positive is down
  const h = sheet.offsetHeight;
  if (e.type !== "pointercancel" && (v > 0.5 || (d.dy > h * 0.3 && v > -0.2))) closeMore();  // a flick, or most of the way down
  else sheet.style.transform = sheet.style.transition = "";  // spring back
}
sheet.addEventListener("pointerup", endDrag);
sheet.addEventListener("pointercancel", endDrag);
sheet.addEventListener("click", (e) => {
  if (sheet.dragged) { e.stopPropagation(); e.preventDefault(); sheet.dragged = false; }
}, true);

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
  growChat();
  sendChat(text);
});
$("#chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); }
});
// iPhone: the box starts one line tall and grows with what you type (up to about five lines), like Messages
const PHONE = matchMedia("(max-width: 760px)");
function growChat() {
  const t = $("#chat-input");
  t.style.height = "";
  if (PHONE.matches && t.value) t.style.height = `${Math.min(t.scrollHeight + 2, 150)}px`;
}
function phonePlaceholder() {
  const t = $("#chat-input");
  t.dataset.deskPlaceholder ??= t.placeholder;
  t.placeholder = PHONE.matches ? t.dataset.phonePlaceholder : t.dataset.deskPlaceholder;
  growChat();
}
$("#chat-input").addEventListener("input", growChat);
PHONE.addEventListener("change", phonePlaceholder);
phonePlaceholder();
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
  $("#screen-summary").textContent = st.average == null ? ""  // the chart already says nothing's been counted
    : `You've averaged ${st.average} minutes a day this week, against a healthy limit of ${st.limit}.` +
      (st.days_over_limit ? ` You went over on ${st.days_over_limit} ${st.days_over_limit === 1 ? "day" : "days"}.` : " You stayed under every day.");
  return dash;
}

const statTiles = (items) => items.map(([v, l]) => `<div class="stat"><div class="v">${esc(v)}</div><div class="l">${esc(l)}</div></div>`).join("");

// ------------------------------------------------------------ planner & reminders
// a teacher's assignment, project or test that's still open: help from Peer, and study material
let TASKS = {};
function getStarted(t) {
  if (t.source !== "class" || t.posted_by_role !== "teacher" || !["assignment", "project", "exam"].includes(t.kind) || t.mark) return "";
  if (t.kind === "exam" && t.done) return "";
  return `<div class="get-started">
      <button class="small" data-help="${t.key}">${t.kind === "exam" ? "Help me prepare" : "Help me write it"}</button>
      <button class="link" data-guide="${t.key}" aria-expanded="false" aria-controls="guide-${t.key}">Study material</button>
    </div>
    <div class="guide" id="guide-${t.key}" hidden></div>`;
}

async function toggleGuide(btn) {
  const key = btn.dataset.guide, box = $(`#guide-${key}`);
  box.hidden = !box.hidden;
  btn.setAttribute("aria-expanded", !box.hidden);
  if (box.hidden || box.dataset.loaded) return;
  box.innerHTML = '<p class="muted">Finding material for this…</p>';
  try {
    const g = await api(`/api/tasks/${key}/guide`);
    box.dataset.loaded = "1";
    const tm = g.teacher_material || [];  // the teacher's own notes for this paper come first
    box.innerHTML = (tm.length ? `<p class="guide-topics"><span>From your teacher</span></p>
      <ul class="guide-links">${tm.map((m) => `<li><a href="/api/materials/${m.id}/file" download>${esc(m.label)}</a><span>${esc(m.file_name)}</span></li>`).join("")}</ul>` : "")
      + `<p class="guide-tip">${esc(g.tip)}</p>
      <p class="guide-topics"><span>Read up on</span> ${g.topics.map(esc).join(" · ")}</p>
      <ul class="guide-links">${g.links.map((l) => `<li><a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.title)}</a><span>${esc(l.site)}</span></li>`).join("")}</ul>`;
  } catch { box.innerHTML = '<p class="muted">Couldn\'t load the material just now. Try again in a moment.</p>'; }
}

async function loadTasks() {
  const tasks = await api("/api/tasks");
  TASKS = Object.fromEntries(tasks.map((t) => [t.key, t]));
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
      ? `<span class="crowd" title="Classmates who have finished this">${t.class_done} of ${t.class_size} ${t.assignment ? "submitted" : "done"}</span>` : "";
    const canRemove = t.source === "mine" || t.mine;
    if (t.assignment) return assignmentRow(t, from, badge, crowd);
    return `<li class="${t.done ? "done" : ""} ${t.source}">
      <input type="checkbox" data-key="${t.key}" ${t.done ? "checked" : ""} aria-label="Mark done">
      <div class="t-main"><div class="t-title">${esc(t.title)} ${from}</div>
        <div class="t-meta">${esc(t.subject || t.kind)} · ${t.done ? "done" : whenDue(t.due_at)} ${badge} ${crowd}</div>
        ${t.details ? `<div class="t-details">${esc(t.details)}</div>` : ""}${getStarted(t)}</div>
      ${canRemove ? `<button class="icon-btn" data-del="${t.key}" aria-label="Remove" title="Remove">remove</button>` : ""}</li>`;
  }).join("") || '<li class="muted">Nothing on the list. Add your next deadline on the left and I\'ll keep an eye on it.</li>';
}

// ------------------------------------------------------------ assignments: submit, then see marks
const fmtNum = (n) => (Math.round(n * 10) / 10).toString();
const fmtSize = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`);
const UPLOAD_TYPES = ".pdf,.png,.jpg,.jpeg,.webp,.heic,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.txt,.c,.cpp,.h,.py,.java,.zip";

function assignmentRow(t, from, badge, crowd) {
  const sub = t.submission, mark = t.mark, max = t.assignment.max_score == null ? null : fmtNum(t.assignment.max_score);
  const label = t.kind === "project" ? "Project" : "Assignment";
  const state = mark ? "marked" : sub ? "handed-in" : "";
  const fileLink = sub && sub.file_name
    ? ` · <a href="/api/submissions/${sub.id}/file">${esc(sub.file_name)}</a> <span class="muted">(${fmtSize(sub.file_size)})</span>` : "";
  let status;
  if (mark) {
    status = `<div class="result"><span class="score">${fmtNum(mark.score)} / ${max}</span>${mark.remarks ? `<span class="remarks">${esc(mark.remarks)}</span>` : ""}</div>
      <div class="t-meta">${sub ? `Submitted ${fmtDate(sub.submitted_at)}${sub.late ? " · late" : ""}${fileLink}` : "Marked without a submission"}</div>`;
  } else if (sub) {
    status = `<div class="t-meta handed">Submitted ${fmtDate(sub.submitted_at)}${sub.late ? ' <span class="badge overdue">late</span>' : ""}${fileLink}
      · <button class="link" data-toggle-submit="${t.key}">change it</button></div>`;
  } else {
    status = `<button class="primary small" data-toggle-submit="${t.key}">${t.kind === "project" ? "Submit project" : "Submit"}</button>`;
  }
  const form = mark ? "" : `
    <form class="submit-form" data-key="${t.key}" hidden>
      <textarea name="body" rows="3" placeholder="${t.kind === "project" ? "Describe your project, or add a note for your teacher" : "Type your answer, or a note for your teacher"}">${esc(sub ? sub.body : "")}</textarea>
      <div class="submit-row">
        <input type="file" name="file" accept="${UPLOAD_TYPES}" aria-label="Attach a file">
        <button class="primary">${sub ? "Submit again" : "Submit"}</button>
      </div>
      <p class="hint">PDF, Word, PowerPoint, images, code or ZIP, up to 10 MB.${sub && sub.file_name ? " Leave the file empty to keep the one you sent." : ""}
        <button type="button" class="link" data-draft="${t.key}">Check my draft with Peer</button> before you submit it.</p>
    </form>`;
  return `<li class="assignment-row ${state}">
    <span class="hand-in-state" title="${mark ? "Marked" : sub ? "Submitted" : "Not submitted yet"}" aria-hidden="true"></span>
    <div class="t-main"><div class="t-title">${esc(t.title)} ${from}</div>
      <div class="t-meta">${t.kind === "project" ? '<span class="badge">project</span> ' : ""}${esc(t.subject || label)} · ${sub ? "due " + whenDue(t.due_at).replace(/^was due /, "") : whenDue(t.due_at)}${max ? ` · out of ${max} marks` : ""} ${sub ? "" : badge} ${crowd}</div>
      ${t.details ? `<div class="t-details">${esc(t.details)}</div>` : ""}
      <div class="assignment-status">${status}</div>${form}${getStarted(t)}
    </div></li>`;
}

$("#task-list").addEventListener("click", (e) => {
  const help = e.target.closest("[data-help]");
  if (help) return helpWith(TASKS[help.dataset.help]);
  const guide = e.target.closest("[data-guide]");
  if (guide) return toggleGuide(guide);
  const draftBtn = e.target.closest("[data-draft]");
  if (draftBtn) {
    const draft = $(`.submit-form[data-key="${draftBtn.dataset.draft}"] textarea`).value.trim();
    if (!draft) return toast("Write some of it in the box first, then Peer can give you feedback.");
    return checkDraft(TASKS[draftBtn.dataset.draft], draft);
  }
  const key = e.target.dataset.toggleSubmit;
  if (!key) return;
  const form = $(`.submit-form[data-key="${key}"]`);
  form.hidden = !form.hidden;
  if (!form.hidden) form.querySelector("textarea").focus();
});

$("#task-list").addEventListener("submit", async (e) => {
  if (!e.target.matches(".submit-form")) return;
  e.preventDefault();
  const form = e.target, btn = form.querySelector("button.primary");
  btn.disabled = true;
  try {
    const res = await fetch(`/api/tasks/${form.dataset.key}/submit`, { method: "POST", body: new FormData(form) });
    if (res.status === 401) { location.href = signInPage(); return; }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "That didn't go through. Try again.");
    // praise when it's on time; kind, guilt-free words when it's late
    if (data.message) peerNote(data.message);
    else toast(data.late ? "Submitted. Your teacher can see it now." : "Submitted on time. Your teacher can see it now.");
    loadTasks();
    loadDashboard();
  } catch (err) {
    toast(err.message);
    btn.disabled = false;
  }
});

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
    const { message } = await api(`/api/tasks/${e.target.dataset.key}`, { method: "PATCH", body: { done: e.target.checked } });
    if (e.target.checked) message ? peerNote(message) : toast("Crossed off.");
    loadTasks();
    if (e.target.checked) loadDashboard();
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

// ------------------------------------------------------------ system notifications, phones included
// Every notification goes through Peer's service worker: Android Chrome refuses `new Notification()`, and an
// iPhone only allows notifications in Peer added to the Home Screen, again only from a service worker.
const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const isHomeScreenApp = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const canNotify = () => "Notification" in window && Notification.permission === "granted";
// A phone or tablet pauses Peer's page as soon as another app is in front, so the page's own timers stop.
// There the server sends the "away" reminders by push instead (see startAway).
const isPhone = isIOS || /Android|Mobi/i.test(navigator.userAgent) || navigator.userAgentData?.mobile === true;
let pushToken = null;  // this device's push address, once push is set up
let swReady = null;
function serviceWorker() {
  if (!("serviceWorker" in navigator)) return Promise.reject(new Error("This browser has no service workers."));
  swReady ||= navigator.serviceWorker.register("/firebase-messaging-sw.js")
    .then(() => navigator.serviceWorker.ready)
    .catch((e) => { swReady = null; throw e; });
  return swReady;
}
async function systemNote(title, { body = "", tag, url = "/" } = {}) {
  if (!canNotify()) return;
  const opts = { body, icon: "/static/icon-192.png", data: { url }, ...(tag ? { tag, renotify: true } : {}) };
  try {
    await (await serviceWorker()).showNotification(title, opts);
  } catch (e) {  // no service worker (an older desktop browser): the page's own kind still works there
    try {
      const n = new Notification(title, opts);
      n.onclick = () => { window.focus(); openFromNote(url); n.close(); };
    } catch { console.warn("notification", e); }
  }
}
async function closeNotes(tag) {
  try { (await (await serviceWorker()).getNotifications({ tag })).forEach((n) => n.close()); } catch {}
}
function openFromNote(url) {
  const hash = String(url || "").split("#")[1];
  if (hash) location.hash = hash;
}
if ("serviceWorker" in navigator) {  // tapped a notification while Peer was open: go to the page it's about
  navigator.serviceWorker.addEventListener("message", (e) => { if (e.data?.type === "open") { window.focus(); openFromNote(e.data.url); } });
  navigator.serviceWorker.startMessages?.();
}
// Why this browser can't show notifications, and what to do about it
function noNotificationsHelp() {
  if (isIOS && !isHomeScreenApp) return "On iPhone and iPad, add Peer to your Home Screen first: tap Share, then Add to Home Screen. Open Peer from there and turn notifications on.";
  if (!window.isSecureContext) return "Notifications only work on Peer's secure address (one starting with https://).";
  return "This browser can't show notifications, sorry.";
}
function blockedHelp() {
  if (isIOS) return "Notifications are off for Peer. Turn them on in Settings → Notifications → Peer.";
  if (matchMedia("(pointer: coarse)").matches) return "Notifications are blocked for Peer. Tap the icon next to the address, then Permissions → Notifications → Allow.";
  return "Your browser is blocking notifications. Click the padlock next to the address to allow them.";
}

const loadScript = (src) => new Promise((ok, fail) => {
  const el = document.createElement("script");
  el.src = src; el.onload = ok; el.onerror = () => fail(new Error(`Couldn't load ${src}`));
  document.head.appendChild(el);
});

// Push from the server (reminders with Peer closed), once notifications are allowed. Asking for permission is
// done before this, straight from the tap: an iPhone refuses a request that comes after other work.
async function setupPush() {
  if (!canNotify() || !("serviceWorker" in navigator)) return false;
  const cfg = await api("/api/push/config");
  if (!cfg.enabled) return false;
  if (!window.firebase) {
    const base = `https://www.gstatic.com/firebasejs/${cfg.sdkVersion}`;
    await loadScript(`${base}/firebase-app-compat.js`);
    await loadScript(`${base}/firebase-messaging-compat.js`);
  }
  if (!firebase.apps.length) firebase.initializeApp(cfg.config);
  const messaging = firebase.messaging();
  const token = await messaging.getToken({ vapidKey: cfg.vapidKey, serviceWorkerRegistration: await serviceWorker() });
  if (!token) return false;
  await api("/api/push/register", { method: "POST", body: { token } });
  pushToken = token;
  if (!pushActive) {
    messaging.onMessage(({ data = {} }) => {  // Peer open in front: the service worker leaves it to the page
      if (data.tag === "peer-away") return;  // a "come back" reminder, and they're back
      toast(`${data.title}: ${data.body}`);
      systemNote(data.title || "Peer", { body: data.body, url: data.url || "/" });
      loadDashboard();
    });
  }
  pushActive = true;
  return true;
}

$("#notify-btn").addEventListener("click", async () => {
  if (!("Notification" in window)) return toast(noNotificationsHelp());
  // ask first, straight from the tap (an iPhone refuses a request that comes after other work)
  const perm = Notification.permission === "default" ? await Notification.requestPermission() : Notification.permission;
  if (perm === "denied") return toast(blockedHelp());
  if (perm !== "granted") return toast("Tap Allow when your browser asks, and Peer can remind you.");
  try {
    if (await setupPush()) { toast("Done. Reminders will reach you even with Peer closed."); loadStatus(); return; }
  } catch (e) { console.error(e); toast(`Notifications are on, but reminders with Peer closed couldn't be set up: ${e.message}`); return; }
  systemNote("Notifications are on", { body: "Peer will remind you here while it's open.", url: "/#planner" });
  toast("On. Peer will remind you while it's open.");
  if ($("#tab-focus").classList.contains("active")) loadScreen();
});
$("#push-test-btn").addEventListener("click", async () => {
  const r = await api("/api/push/test", { method: "POST" });
  toast(r.sent === 1 ? "Sent. Check your notifications." : `Sent to ${r.sent} devices.`);
});

async function checkReminders() {
  // Firebase handles reminders server-side when push is active
  if (pushActive || !canNotify()) return;
  const tasks = await api("/api/tasks");
  const sent = JSON.parse(localStorage.getItem("peer-notified") || "{}");
  const now = Date.now();
  for (const t of tasks.filter((t) => !t.done)) {
    const left = new Date(t.due_at).getTime() - now;
    for (const [key, win, label] of [["24h", 24 * 3600e3, "in 24 hours"], ["1h", 3600e3, "within the hour"]]) {
      const id = `${t.id}-${key}`;
      if (left > 0 && left <= win && !sent[id]) {
        systemNote(t.title, { body: `Due ${label} (${whenDue(t.due_at)}).`, tag: `due-${id}`, url: "/#planner" });
        sent[id] = 1;
      }
    }
  }
  localStorage.setItem("peer-notified", JSON.stringify(sent));
}

// ------------------------------------------------------------ focus timer
// It follows the real clock: browsers slow timers down in background tabs, so counting ticks would drift.
const timer = { left: 25 * 60, total: 25 * 60, id: null, distractions: 0, phase: "ready", startedAt: null, endsAt: null };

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
  setTitle();
}

// The tab's title: the timer while it runs, and a nudge to come back while the student is on another site or app
function setTitle() {
  const t = $("#timer").textContent;
  document.title = away.since ? (timer.phase === "focus" ? `${t} left · come back to Peer` : "Come back when you're ready · Peer")
    : timer.phase === "ready" ? "Peer · your study assistant" : `${t} · ${timer.phase === "focus" ? "focusing" : "break"}`;
}

function tick() {
  timer.left = Math.max(0, Math.round((timer.endsAt - Date.now()) / 1000));
  if (timer.left <= 0) {
    clearInterval(timer.id); timer.id = null;
    if (timer.phase === "focus") {
      saveSession(Math.round(timer.total / 60));
      timer.phase = "break";
      timer.left = timer.total >= 50 * 60 ? 10 * 60 : 5 * 60;
      timer.endsAt = Date.now() + timer.left * 1000;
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
  systemNote(title, { body, tag: "peer-timer", url: "/#focus" });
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
  timer.endsAt = Date.now() + timer.left * 1000;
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
// A line of motivation for a distraction note: never the one Peer has just shown
function freshLine(seed) {
  const lines = leavingMsg?.lines || ["Every time you come back, your focus gets a little stronger.", "Future you will be glad you finished this."];
  const pick = lines[seed % lines.length];
  return pick === peerNote.lastQuote ? lines[(seed + 1) % lines.length] : pick;
}
const DISTRACTED = [
  ["Noted. Back to it", "Whatever it was can wait for the break."],
  ["Twice now, and that's okay", "Try putting your phone face down and out of reach until the timer ends."],
  ["Still here, still going", "Noticing a distraction and coming back is exactly the skill you're building."],
  ["Keep coming back", "A lot pulling at you today? After this one, try a 15-minute session; shorter ones are easier to protect."],
];
$("#distraction-btn").addEventListener("click", () => {
  if (timer.phase !== "focus") return toast("Start the timer first.");
  timer.distractions += 1;
  renderTimer();
  const [title, body] = DISTRACTED[Math.min(timer.distractions, DISTRACTED.length) - 1];
  peerNote({ title, tone: "focus", quote: freshLine(timer.distractions + new Date().getDate()),
             body: `${body} ${plural(Math.max(1, Math.ceil(timer.left / 60)), "minute", "minutes")} to go.` });
});

// ------------------------------------------------------------ screen time: time away from Peer (nothing to install)
// While Peer is open, the page notices when the student switches to another tab, site or app, and
// for how long. Browsers don't let a page see *which* site, so Peer says "other sites or apps".
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const dayName = (day, style = "short") => new Date(`${day}T12:00`).toLocaleDateString(undefined, { weekday: style });
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
function awayText(seconds) {
  if (seconds < 60) return `${seconds} seconds`;
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

async function loadScreen() {
  if (isTeacher()) return;
  const sc = await api("/api/screen");
  const a = sc.away;
  const on = canNotify();
  $("#screen-status").innerHTML = on ? (isPhone && pushActive ? "Reminders on, even when you switch to other apps" : "Reminders on while Peer is open")
    : 'Reminders are off. <button class="link" id="away-notify-btn">Turn them on</button>';
  $("#screen-today-total").textContent = a.minutes;
  $("#away-facts").textContent = a.times
    ? `${plural(a.times, "time", "times")} away from Peer · longest ${a.longest_minutes} min` + (a.focus_times ? ` · ${a.focus_times} during focus sessions` : "")
      + (a.headsups ? ` · ${plural(a.headsups, "heads-up", "heads-ups")} as you left` : "")
    : "You haven't been away from Peer for long today.";
  $("#away-list").innerHTML = a.stretches.map((s) => `
    <li><span>${esc(clock(s.started_at))}</span><b>${esc(awayText(s.seconds))}</b>${s.focus ? "<small>focus session</small>" : ""}</li>`).join("");

  // last 7 days: the same bar chart as the Progress page, with the healthy limit as the line
  barChart($("#screen-week"), sc.week.map((d, i) => {
    const parts = [d.away ? `away from Peer ${d.away}` : "", d.manual != null ? `you logged ${d.manual}` : "", d.auto ? `extension ${d.auto}` : ""].filter(Boolean);
    return { label: i === sc.week.length - 1 ? "Today" : dayName(d.day), value: d.total,
             tip: `${dayName(d.day, "long")}: ${d.total} min` + (parts.length > 1 ? ` (${parts.join(", ")})` : "") };
  }), { target: sc.limit, targetLabel: `healthy limit · ${sc.limit} min`, unit: " min",
        max: niceMax(Math.max(sc.limit, ...sc.week.map((d) => d.total)) * 1.1), empty: "Nothing counted this week yet." });

  $("#screen-nudges").innerHTML = sc.nudges.length ? `
    <p class="label">Peer's reminders today</p>
    <ul class="screen-nudge-list">${sc.nudges.map((n) => `
      <li><b>${esc(n.title)}</b> <span class="muted">${esc(clock(n.created_at))}</span>
        <p>${esc(n.body)}</p></li>`).join("")}</ul>
    ${sc.nudges_total > sc.nudges.length ? `<p class="muted">and ${sc.nudges_total - sc.nudges.length} earlier today</p>` : ""}` : "";
}
$("#screen-status").addEventListener("click", async (e) => {
  if (e.target.id !== "away-notify-btn") return;
  $("#notify-btn").click();  // the same switch as on About you
  setTimeout(loadScreen, 1500);
});

const AWAY = {
  graceMs: 15 * 1000,                                       // shorter is a glance, not counted
  maxMs: 3 * 3600 * 1000,                                   // longer is probably a closed laptop
  welcomeMs: 30 * 60 * 1000,                                // back after this long: a welcome note, not just a toast
  focusAt: [20, 60, 120, 180, 300, 420, 600, 900, 1200, 1500, 1800],  // seconds away during a focus session: remind then
  otherAt: [120, 300, 600, 900, 1200, 1800, 2700, 3600, 5400, 7200, 9000, 10800],
};
const away = { since: null, focus: false, next: 0, counted: false, loop: null, blurWait: null, leaveWait: null, filePicker: false,
               server: false };  // server: on a phone, the server is sending this stretch's reminders
const peerTabs = "BroadcastChannel" in window ? new BroadcastChannel("peer-away") : null;
let otherPeerTabAt = 0;  // another Peer tab was in front at this time: switching between Peer tabs isn't "away"
peerTabs?.addEventListener("message", (e) => { if (e.data === "here") { otherPeerTabAt = Date.now(); if (away.since) stopAway(); } });

// on a phone, Peer on screen is Peer in front (a phone may not report focus after switching back)
const peerInFront = () => !document.hidden && (isPhone || document.hasFocus());
const watching = () => ME && !isTeacher();

function startAway(at = Date.now()) {
  if (away.since || !watching()) return;
  Object.assign(away, { since: at, focus: timer.phase === "focus", next: 0, counted: false, server: false });
  setTitle();
  if (isPhone) {
    // The phone is about to pause this page. With push on, the server sends the heads-up now and the reminders
    // after; and the start is kept, in case the phone closes Peer while they're away.
    away.server = pushActive && !!pushToken;
    if (away.server) beacon("/api/away/start", { token: pushToken, focus: away.focus, focus_left: away.focus ? timer.left : null });
    saveAway();
    if (away.server) return;
  }
  away.loop = setInterval(checkAway, 5000);
  // a moment's wait, so moving into another Peer tab (which says "here" straight away) isn't mistaken for leaving
  away.leaveWait = setTimeout(leavingNote, 1500);
}

function stopAway() {
  clearInterval(away.loop);
  clearTimeout(away.leaveWait);
  if (away.server) beacon("/api/away/end", {});  // no more reminders from the server
  away.since = null;
  away.server = false;
  forgetAway();
  closeNotes("peer-away");  // back in Peer: the "come back" note has done its job
  setTitle();
}

// A request that still goes out while the phone pauses the page. A beacon's body is sent as text.
function beacon(url, data) {
  const body = JSON.stringify(data);
  try { if (navigator.sendBeacon?.(url, body)) return; } catch {}
  fetch(url, { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body }).catch(() => {});
}

// On a phone: when they left, kept on the phone, so the time still counts if the phone closes Peer meanwhile
const AWAY_SAVED = "peer-away";
function saveAway() {
  try { localStorage.setItem(AWAY_SAVED, JSON.stringify({ uid: ME.user.id, since: away.since, focus: away.focus, server: away.server })); } catch {}
}
function forgetAway() { try { localStorage.removeItem(AWAY_SAVED); } catch {} }
// Peer opened again after the phone closed it while they were away: count that time, and welcome them back
function resumeAway() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(AWAY_SAVED)); } catch {}
  if (!saved || away.since || !watching() || saved.uid !== ME.user.id || !(saved.since > 0)) { forgetAway(); return false; }
  Object.assign(away, { since: saved.since, focus: !!saved.focus, server: !!saved.server, counted: false });
  backToPeer();
  return true;
}

// What to say the instant they leave. Fetched ahead of time, so it can appear immediately.
let leavingMsg = null;
async function refreshLeaving() {
  if (!watching()) return;
  try {
    const res = await fetch("/api/away/leaving");
    if (res.ok) leavingMsg = await res.json();
  } catch {}
}
setInterval(() => { if (watching() && peerInFront()) refreshLeaving(); }, 5 * 60 * 1000);

// The moment the student moves to another site or app: "You have a task to do, so don't get distracted".
function leavingNote() {
  if (!away.since || Date.now() - otherPeerTabAt < 3000) return;
  const m = leavingMsg || {
    away: { title: "You have a task to do", body: "Don't get distracted; come back to Peer and keep going.", url: "/#planner" },
    focus: { title: "Stay with your focus session", body: "You have a task to do, so don't get distracted. {left} left on your focus timer.", url: "/#focus" },
  };
  const n = { ...(away.focus ? m.focus : m.away) };
  n.body = n.body.replace("{left}", plural(Math.max(1, Math.ceil(timer.left / 60)), "minute", "minutes"));
  showAwayNote(n);
  fetch("/api/away/left", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ title: n.title, body: n.body }) }).catch(() => {});
}

async function showAwayNote(n) {
  if (!canNotify()) return;
  await systemNote(n.title, { body: n.body, tag: "peer-away", url: n.url || "/#planner" });  // replaces the last one
  if (!away.since) closeNotes("peer-away");  // came back while it was being shown
}

// While away: at each mark, an encouraging notification saying how long it's been.
async function checkAway() {
  if (!away.since) return;
  if (peerInFront()) return backToPeer();
  if (Date.now() - otherPeerTabAt < 15000) return stopAway();
  const ms = Date.now() - away.since;
  if (ms > AWAY.maxMs) return stopAway();
  const marks = away.focus ? AWAY.focusAt : AWAY.otherAt;
  let due = false;
  while (away.next < marks.length && ms >= marks[away.next] * 1000) { away.next += 1; due = true; }
  if (!due) return;
  if (away.focus && !away.counted) { away.counted = true; timer.distractions += 1; renderTimer(); }
  const seconds = Math.round(ms / 1000);
  let n = null;
  try {
    n = (await api("/api/away/nudge", { method: "POST", body: { seconds, focus: away.focus, focus_left: away.focus ? timer.left : null } })).nudge;
  } catch {}
  if (!away.since) return;  // came back while Peer was writing it
  n = n || { title: away.focus ? "Your focus session is waiting" : "Ready to come back?", url: "/#focus",
             body: `You've been on other sites or apps for ${awayText(seconds)}. Come back to Peer when you're ready.` };
  showAwayNote(n);
}

// Back: say how long it was, and keep it in today's screen time.
async function backToPeer() {
  if (!away.since) return;
  const ms = Date.now() - away.since;
  const wasFocus = away.focus, counted = away.counted;
  stopAway();
  refreshLeaving();
  if (ms < AWAY.graceMs || ms > AWAY.maxMs) return;
  if (wasFocus && !counted) { timer.distractions += 1; renderTimer(); }
  const seconds = Math.round(ms / 1000);
  let today = null;
  try {
    today = await api("/api/away", { method: "POST", body: { seconds, focus: wasFocus, focus_left: wasFocus && timer.phase === "focus" ? timer.left : null } });
  } catch {}
  const left = wasFocus && timer.phase === "focus" ? ` ${plural(Math.ceil(timer.left / 60), "minute", "minutes")} left on your focus timer.` : "";
  // back after a long break: that's a fresh start, so a proper welcome with something to keep them going
  if (ms >= AWAY.welcomeMs) {
    try { if (await welcomeNote(seconds)) return; } catch {}
  }
  if (today?.message) {  // how long it was, a line of motivation, what's next
    if (today.message.quote === peerNote.lastQuote) today.message.quote = freshLine(today.times);
    peerNote(today.message, { queue: true });
  }
  else toast(`Welcome back. You were on other sites or apps for ${awayText(seconds)}.${left}` +
             (today && today.times > 1 ? ` That's ${today.minutes} min away from Peer today.` : ""));
  if ($("#tab-focus").classList.contains("active")) loadScreen();
}

function whereIsStudent() {
  if (!watching()) return;
  if (peerInFront()) {
    clearTimeout(away.blurWait); away.blurWait = null; away.filePicker = false;
    peerTabs?.postMessage("here");
    backToPeer();
    return;
  }
  if (document.hidden) {  // another tab, or minimised; on a phone, another app
    clearTimeout(away.blurWait); away.blurWait = null;
    if (!away.filePicker) startAway();  // a phone hides Peer while its file chooser or camera is open
    return;
  }
  // Peer still on screen but another window or app has the keyboard: it counts once it lasts
  if (away.filePicker || away.blurWait || away.since) return;
  const at = Date.now();
  away.blurWait = setTimeout(() => { away.blurWait = null; if (!peerInFront() && !away.filePicker) startAway(at); }, AWAY.graceMs);
}
document.addEventListener("visibilitychange", whereIsStudent);
addEventListener("blur", whereIsStudent);
addEventListener("focus", whereIsStudent);
addEventListener("pageshow", whereIsStudent);  // a phone brought back a paused page
// choosing a file to submit opens a window outside Peer; that isn't being away
document.addEventListener("click", (e) => { if (e.target.matches?.('input[type="file"]')) away.filePicker = true; }, true);
setInterval(() => { if (watching() && peerInFront()) peerTabs?.postMessage("here"); }, 10000);

// ------------------------------------------------------------ progress
async function loadProgress() {
  const d = await loadDashboard();
  const avg = d.performance.length ? Math.round(d.performance.reduce((a, s) => a + s.average, 0) / d.performance.length) : null;

  // one sentence, then four numbers
  const HEADLINE = {
    low: ["You're on track.", "Keep doing what you're doing."],
    moderate: ["A few things need a little attention.", "Start with the first step below."],
    high: ["This week needs some attention.", "One small step today makes a real difference. Start with the first one below."],
  }[d.risk.level];
  $("#week-headline").innerHTML = `<b>${HEADLINE[0]}</b> ${HEADLINE[1]}`;
  $("#kpis").innerHTML = statTiles([
    [`${d.activity.active_days} of 7`, "days you showed up"],
    [d.focus.minutes, "minutes studied"],
    [avg == null ? "–" : `${avg}%`, avg == null ? "average mark (none yet)" : "average mark"],
    [d.completed.length, d.completed.length === 1 ? "task done" : "tasks done"],
  ]);

  // what they finished this week: ticked off or submitted, on time or late (kindly)
  $("#done-list").innerHTML = d.completed.map((t) => `<li>
      <div><b>${esc(t.title)}</b><small>${[t.subject, (t.submitted ? "submitted" : "done") + (t.on_time ? " on time" : "")].filter(Boolean).map(esc).join(" · ")}</small></div>
      <span class="score">${fmtDay(t.done_at)}</span></li>`).join("")
    || '<li class="empty">Nothing finished yet this week. Tick off one small thing in Plan and it shows up here.</li>';

  // at most two steps, each with the plain reason behind it
  $("#interventions").innerHTML = d.interventions.slice(0, 2).map((i) => `<li><div><b>${esc(i.title)}.</b> ${esc(i.text)}${
      i.code !== "low_engagement" && i.evidence ? `<br><small>${esc(i.evidence)}</small>` : ""}</div>
      <button data-go="${i.target}">Open</button></li>`).join("") || '<li class="empty">Nothing to fix right now. Keep going.</li>';

  const target = (await api("/api/profile")).daily_study_target;
  barChart($("#study-chart"), d.activity.daily_study.map((x) => ({ label: fmtWeekday(x.day), value: x.minutes, tip: `${fmtDay(x.day)}: ${x.minutes} minutes` })),
    { target, targetLabel: `daily goal, ${target} min`, unit: "min", empty: "Nothing studied with the Focus timer this week yet. Start a session and it'll show up here." });

  // marks from teachers, newest first: what it was, the marks, and the teacher's remark
  $("#marks-list").innerHTML = (await api("/api/assessments")).map((a) => `<li>
      <div><b>${esc(a.title)}</b><small>${esc(a.subject)} · ${esc(a.kind_label)} · ${fmtDay(a.taken_at)}</small>${
        a.remarks ? `<p class="remarks">${esc(a.remarks)}</p>` : ""}</div>
      <span class="score"><b>${fmtNum(a.score)}</b> / ${fmtNum(a.max_score)}</span></li>`).join("")
    || '<li class="empty">No marks yet. They appear here as soon as your teachers enter them.</li>';
}

$("#interventions").addEventListener("click", (e) => { if (e.target.dataset.go) showTab(e.target.dataset.go); });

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

// ------------------------------------------------------------ study material: teachers upload it (Upload Study Material tab), students get
// it on their dashboard and Reading list, and Peer answers from it. By subject: complete material first, then chapter by chapter.
const filesWord = (n) => `${n} ${n === 1 ? "file" : "files"}`;
const isNewMaterial = (iso) => Date.now() - new Date(iso) < 3 * 864e5;

function materialsHTML(list, teacher) {
  if (!list.length) return `<p class="muted materials-empty">${teacher
    ? "Nothing uploaded for this class yet."
    : "Your teachers haven't shared any study material yet. When they do, it shows up here."}</p>`;
  const groups = new Map();
  list.forEach((m) => groups.set(m.subject, [...(groups.get(m.subject) || []), m]));
  return [...groups].map(([subject, items]) => `
    <div class="material-group"><h3>${esc(subject)}</h3><ul class="material-items">${items.map((m) => `
      <li>
        <div class="material-main">
          <span class="material-title">${esc(m.label)}${!teacher && isNewMaterial(m.created_at) ? ' <span class="badge soon">new</span>' : ""}</span>
          <span class="material-meta">${esc(m.file_name)} · ${fmtSize(m.file_size)} · ${m.mine ? "you" : esc(m.teacher || "your teacher")}, ${fmtDay(m.created_at)}${
            teacher ? ` · ${m.readable ? "Peer can use it" : "Peer can't read this file"}` : ""}</span>
          ${m.note ? `<p class="material-note">${esc(m.note)}</p>` : ""}
        </div>
        <div class="material-actions">
          ${!teacher && m.readable ? `<button class="small" data-ask-material="${m.id}">Ask Peer</button>` : ""}
          <a class="button-link small" href="/api/materials/${m.id}/file" download aria-label="Download ${esc(`${subject}, ${m.label}`)}">Download</a>
          ${teacher && m.mine ? `<button class="danger small" data-del-material="${m.id}" data-title="${esc(`${subject}: ${m.label}`)}">Delete</button>` : ""}
        </div>
      </li>`).join("")}</ul></div>`).join("");
}

// students: Reading list (everything) and the dashboard (the newest few); "Ask Peer" starts a chat about it
let MATERIALS = {};
async function studentMaterials() {
  const list = await api("/api/class/materials");
  MATERIALS = Object.fromEntries(list.map((m) => [m.id, m]));
  return list;
}
async function loadStudentMaterials() {
  const list = await studentMaterials();
  $("#student-material-count").textContent = list.length ? filesWord(list.length) : "";
  $("#student-materials").innerHTML = materialsHTML(list, false);
}
async function loadDashMaterials() {
  const list = await studentMaterials();
  const newest = [...list].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id).slice(0, 4);
  $("#dash-materials").innerHTML = newest.map((m) => `
    <li><span class="dm-title">${esc(m.subject)}: ${esc(m.label)}${isNewMaterial(m.created_at) ? ' <span class="badge soon">new</span>' : ""}</span>
      <span class="dm-actions">${m.readable ? `<button class="link" data-ask-material="${m.id}">Ask Peer</button>` : ""}<a href="/api/materials/${m.id}/file" download>Download</a></span></li>`).join("")
    + (list.length > newest.length ? `<li class="dm-more"><button class="link" data-all-materials>All ${list.length} files on your Reading list</button></li>` : "")
    || '<li class="muted">Nothing from your teachers yet.</li>';
}
$$("#dash-materials, #student-materials").forEach((el) => el.addEventListener("click", (e) => {
  const ask = e.target.closest("[data-ask-material]");
  const m = ask && MATERIALS[ask.dataset.askMaterial];
  if (m) {
    showTab("chat");
    return sendChat(`Help me study ${m.label} of ${m.subject} from my teacher's notes (${m.file_name}). Start with the key ideas in simple words, then ask me two quick questions.`);
  }
  if (e.target.closest("[data-all-materials]")) showTab("resources");
}));

// teachers: pick one of your classes and one of your subjects there, chapter-wise or complete, then the file
let MAT_CLASSES = [];
async function loadMaterialTab() {
  MAT_CLASSES = (await api("/api/teacher/subjects")).classes;
  const sel = $("#mat-class");
  const keep = sel.value || String((ME.cls && ME.cls.id) || "");
  sel.innerHTML = MAT_CLASSES.length
    ? MAT_CLASSES.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")
    : '<option value="" disabled selected>Create a class first (Class → Create Class)</option>';
  if (MAT_CLASSES.some((c) => String(c.id) === keep)) sel.value = keep;
  fillMatSubjects();
  loadMaterialList();
}
function fillMatSubjects() {
  const c = MAT_CLASSES.find((x) => String(x.id) === $("#mat-class").value);
  const sel = $("#mat-subject"), keep = sel.value;
  const papers = c ? c.papers : [];
  sel.innerHTML = papers.length
    ? (papers.length > 1 ? '<option value="" disabled selected>Pick a subject</option>' : "") + papers.map((p) => `<option>${esc(p.name)}</option>`).join("")
    : `<option value="" disabled selected>${c ? "None of your subjects here yet: add them under Tasks / Homework → Subjects handled" : "Pick a class first"}</option>`;
  if (papers.some((p) => p.name === keep)) sel.value = keep;
}
function renderMaterials(list) {
  $("#material-count").textContent = list.length ? filesWord(list.length) : "";
  $("#material-list").innerHTML = materialsHTML(list, true);
}
async function loadMaterialList() {
  const c = MAT_CLASSES.find((x) => String(x.id) === $("#mat-class").value);
  $("#mat-list-title").textContent = c ? `Uploaded for ${c.name}` : "Uploaded";
  if (!c) {
    $("#material-count").textContent = "";
    $("#material-list").innerHTML = '<p class="muted materials-empty">Create a class first, then upload study material for it here.</p>';
    return;
  }
  renderMaterials(await api(`/api/teacher/materials?class_id=${c.id}`));
}
function syncMatKind() {
  const chapter = $('#mat-kind input[value="chapter"]').checked;
  $("#mat-chapter").hidden = !chapter;
  $('#material-form [name="chapter_no"]').required = chapter;
}
$("#mat-class").addEventListener("change", () => { fillMatSubjects(); loadMaterialList(); });
$$('#mat-kind input[name="kind"]').forEach((r) => r.addEventListener("change", syncMatKind));
syncMatKind();
$("#material-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target, btn = form.querySelector("button.primary");
  btn.disabled = true;
  btn.textContent = "Uploading…";
  try {
    const res = await fetch("/api/teacher/materials", { method: "POST", body: new FormData(form) });
    if (res.status === 401) { location.href = signInPage(); return; }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "That didn't upload. Try again.");
    // ready for the next file: same class, subject and kind, the next chapter number
    const chapter = +form.chapter_no.value;
    form.chapter_no.value = form.kind.value === "chapter" && chapter ? Math.min(chapter + 1, 99) : "";
    form.chapter_name.value = form.note.value = form.file.value = "";
    renderMaterials(data);
    const c = MAT_CLASSES.find((x) => String(x.id) === form.class_id.value);
    toast(`Uploaded. Students of ${c ? c.name : "the class"} can download it now, and Peer can help them with it.`);
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Upload";
  }
});
$("#material-list").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-del-material]");
  if (!b || !confirm(`Delete ${b.dataset.title}? Students won't see it any more, and Peer stops using it.`)) return;
  renderMaterials(await api(`/api/teacher/materials/${b.dataset.delMaterial}`, { method: "DELETE" }));
  toast(`${b.dataset.title} deleted.`);
});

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
  fillAccount();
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
    $("#roster").innerHTML = '<tr><td colspan="8" class="muted">You have no class yet. Start one under Create Class.</td></tr>';
    return;
  }
  $("#class-title").textContent = ME.cls.name;
  const others = ME.cls.teachers.filter((n) => n !== ME.user.name);
  $("#class-teachers").textContent = (others.length ? `You teach this class with ${others.join(", ")}. ` : "")
    + "Who's keeping up and who might need a word. You see activity and risk signals, never students' private chats.";
  $("#class-code").textContent = ME.cls.code || "";
  renderSlips();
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
      <span class="class-actions">
        ${ME.cls && c.id === ME.cls.id ? '<span class="muted">viewing now</span>' : `<button data-switch="${c.id}">Open</button>`}
        ${c.can_delete ? `<button class="danger" data-delete-class="${c.id}" aria-expanded="false">Delete</button>` : ""}
      </span>
    </li>`).join("") || '<li class="muted">You\'re not in any class yet.</li>';
}

// Delete a class the teacher no longer needs (only the teacher who created it). What goes is spelled out first;
// a class with students asks what happens to their accounts (kept unless the teacher says otherwise) and for "delete" typed in.
function deleteClassForm(c) {
  const n = c.students, others = c.others || [];
  const them = n === 1 ? "it" : "them";
  return `
  <li class="class-delete">
    <form class="delete-class-form" data-id="${c.id}" data-students="${n}" novalidate>
      <h3>Delete ${esc(c.name)}?</h3>
      <p>Its subjects, homework, mark sheets, discussions and study material are deleted, and its join code stops working.
        ${others.length ? `${esc(others.join(" and "))} also ${others.length === 1 ? "teaches" : "teach"} this class, so it goes for them too. ` : ""}This can't be undone.</p>
      ${n ? `
      <p class="label">${n === 1 ? "The student's account" : `The ${n} students' accounts`}</p>
      <div class="delete-choices" role="radiogroup" aria-label="The students' accounts">
        <label><input type="radio" name="students" value="keep" checked>
          <span><b>Keep ${them}</b><small>They can still sign in and use Peer, and join another class with its code. Their chats and study history stay.</small></span>
          <span class="tick" aria-hidden="true"></span></label>
        <label><input type="radio" name="students" value="delete">
          <span><b>Delete ${them} too</b><small>They can't sign in any more. Their chats, study history and marks are deleted.</small></span>
          <span class="tick" aria-hidden="true"></span></label>
      </div>
      <label class="confirm-word"><span>Type <b>delete</b> to confirm</span>
        <input name="confirm" autocomplete="off" autocapitalize="none" spellcheck="false" enterkeyhint="done"></label>` : ""}
      <div class="row">
        <button type="button" data-cancel>Cancel</button>
        <button class="danger" data-go ${n ? "disabled" : ""}>Delete class</button>
      </div>
    </form>
  </li>`;
}
function closeDeleteForm() {
  $("#my-classes .class-delete")?.remove();
  $$("#my-classes [data-delete-class]").forEach((b) => b.setAttribute("aria-expanded", "false"));
}
$("#my-classes").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-delete-class]");
  if (del) {
    const row = del.closest("li"), wasOpen = del.getAttribute("aria-expanded") === "true";
    closeDeleteForm();
    if (wasOpen) return;  // pressing Delete again closes it
    row.insertAdjacentHTML("afterend", deleteClassForm(ME.classes.find((c) => String(c.id) === del.dataset.deleteClass)));
    del.setAttribute("aria-expanded", "true");
    const form = $("#my-classes .delete-class-form");
    form.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    if (matchMedia("(hover: hover)").matches) ($("[name=confirm]", form) || $("[data-cancel]", form)).focus();  // no keyboard pop-up on phones
    return;
  }
  if (e.target.closest("[data-cancel]")) return closeDeleteForm();
  const id = e.target.dataset.switch;
  if (!id) return;
  await api(`/api/teacher/classes/${id}/switch`, { method: "POST" });
  location.hash = "#class/classes";
  location.reload();
});
$("#my-classes").addEventListener("input", (e) => {  // typed "delete"? chose to delete the accounts too? say so on the button
  const form = e.target.closest(".delete-class-form");
  if (!form) return;
  const go = $("[data-go]", form), n = +form.dataset.students, word = $("[name=confirm]", form);
  if (word) go.disabled = word.value.trim().toLowerCase() !== "delete";
  go.textContent = $("[name=students]:checked", form)?.value === "delete"
    ? `Delete class and ${n} ${n === 1 ? "account" : "accounts"}` : "Delete class";
});
$("#my-classes").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target, go = $("[data-go]", form);
  if (go.disabled) return;
  go.disabled = true;
  try {
    const r = await api(`/api/teacher/classes/${form.dataset.id}`, { method: "DELETE", body: {
      students: $("[name=students]:checked", form)?.value || "keep", confirm: $("[name=confirm]", form)?.value || "" } });
    const kept = r.students - r.students_deleted;
    sessionStorage.setItem("peer-flash", `Deleted ${r.name}` +
      (r.students_deleted ? ` and ${r.students_deleted} student ${r.students_deleted === 1 ? "account" : "accounts"}.` : ".") +
      (kept ? ` ${kept === 1 ? "Its student keeps their account" : `Its ${kept} students keep their accounts`} and can join another class with its code.` : ""));
    location.hash = ME.classes.length > 1 ? "#class/classes" : "#class/create";
    location.reload();
  } catch { go.disabled = false; }
});

// a student who isn't in a class: join one with the code from their teacher
$("#join-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const code = e.target.code.value.trim().toUpperCase();
  if (!code) return e.target.code.focus();
  const btn = $("button", e.target);
  btn.disabled = true;
  try {
    const r = await api("/api/me/join", { method: "POST", body: { code } });
    sessionStorage.setItem("peer-flash", `You've joined ${r.name}.`);
    location.reload();
  } catch { btn.disabled = false; }
});
// Create Class: pick the class and the semester, then add the subjects you teach. Each subject
// added goes into the Subjects dropdown; Delete removes the one picked there.
let SYLLABUS = null;
const newSubjects = [];
function renderNewSubjects(pick) {
  const sel = $("#new-subject-list");
  const n = newSubjects.length;
  sel.innerHTML = n ? newSubjects.map((s) => `<option>${esc(s)}</option>`).join("") : '<option value="">No subjects added yet</option>';
  sel.disabled = !n;
  $("#new-subject-del").disabled = !n;
  if (pick) sel.value = pick;
  $("#new-subject-hint").textContent = n
    ? `${n} ${n === 1 ? "subject" : "subjects"} added. To remove one, pick it in the list and press Delete.`
    : "Add each subject you teach in this class. It shows up in the list above, and you can delete it from there.";
}
// Suggestions while typing: the syllabus papers of this class (BCA, BCA (AI & ML)) not added yet
async function suggestSubjects() {
  const f = $("#new-class-form");
  SYLLABUS = SYLLABUS || await api("/api/syllabus");
  const added = new Set(newSubjects.map((s) => s.toLowerCase()));
  const papers = (f.course.value && f.semester.value && SYLLABUS.papers[`${f.semester.value} Semester ${f.course.value}`]) || [];
  $("#new-subject-ideas").innerHTML = papers.filter((p) => !added.has(p.title.toLowerCase()))
    .map((p) => `<option value="${esc(p.title)}">${esc(p.code)}</option>`).join("");
}
function addNewSubject() {
  const input = $("#new-subject");
  const name = input.value.replace(/\s+/g, " ").trim().slice(0, 60);
  input.focus();
  if (!name) return;
  const already = newSubjects.find((s) => s.toLowerCase() === name.toLowerCase());
  if (already) toast(`${already} is already in the list.`);
  else newSubjects.push(name);
  renderNewSubjects(already || name);
  suggestSubjects();
  input.value = "";
}
$("#new-subject-add").addEventListener("click", addNewSubject);
$("#new-subject").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); addNewSubject(); }  // Enter adds the subject, it doesn't create the class
});
$("#new-subject-del").addEventListener("click", () => {
  const i = newSubjects.indexOf($("#new-subject-list").value);
  if (i < 0) return;
  const [gone] = newSubjects.splice(i, 1);
  renderNewSubjects(newSubjects[Math.min(i, newSubjects.length - 1)]);
  suggestSubjects();
  toast(`${gone} deleted.`);
});
$$("#new-class-form [name=course], #new-class-form [name=semester]").forEach((sel) => sel.addEventListener("change", suggestSubjects));
// A blank form for the next class: on opening the page, coming back to it, and after a class is created
function resetNewClass() {
  $("#new-class-form").reset();
  newSubjects.length = 0;
  renderNewSubjects();
  $("#new-subject-ideas").innerHTML = "";
}
resetNewClass();
window.addEventListener("pageshow", (e) => { if (e.persisted) resetNewClass(); });
$("#new-class-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if ($("#new-subject").value.trim()) addNewSubject();  // typed but Add not pressed yet
  if (!newSubjects.length) { $("#new-subject").focus(); return toast("Add at least one subject you teach in this class."); }
  const data = { course: e.target.course.value, semester: e.target.semester.value, subjects: [...newSubjects] };
  const { code } = await api("/api/teacher/classes", { method: "POST", body: data });  // on an error the entries stay, to fix
  resetNewClass();
  sessionStorage.setItem("peer-new-class-code", code);
  location.hash = "#class/invite";
  location.reload();
});
// ------------------------------------------------------------ teacher: add students from an Excel / CSV sheet
let importFile = null;
const IMPORT_STATUS = { new: "will be added", already: "already in the class", error: "problem" };

async function runImport(confirm) {
  const fd = new FormData();
  fd.append("file", importFile);
  if (confirm) fd.append("confirm", "1");
  const res = await fetch("/api/class/students/import", { method: "POST", body: fd });
  if (res.status === 401) { location.href = signInPage(); return null; }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { toast(data.error || "That sheet couldn't be read."); return null; }
  return data;
}

function renderImportPreview(data) {
  const c = data.counts;
  const rowsHtml = data.rows.map((r) => `<tr class="imp-${r.status}">
      <td class="num muted">${r.row}</td><td>${esc(r.name) || '<span class="muted">–</span>'}</td><td>${esc(r.login) || '<span class="muted">–</span>'}</td>
      <td>${r.status === "error" ? `<span class="badge overdue">problem</span> ${esc(r.error)}` : r.status === "already" ? '<span class="muted">already in the class</span>' : `will be added${r.has_password ? " (password from your sheet)" : ""}`}</td></tr>`).join("");
  $("#import-result").innerHTML = `
    <p class="import-summary"><b>${c.new}</b> new ${c.new === 1 ? "student" : "students"} · ${c.already} already in the class · ${c.error} ${c.error === 1 ? "row" : "rows"} with problems</p>
    <div class="import-table"><table class="table"><thead><tr><th class="num">Row</th><th>Name</th><th>Email or student ID</th><th>What happens</th></tr></thead><tbody>${rowsHtml}</tbody></table></div>
    <div class="sheet-actions">
      ${c.new ? `<button class="primary" id="import-confirm">Add ${c.new} ${c.new === 1 ? "student" : "students"}</button>` : ""}
      <button id="import-cancel">Cancel</button>
      ${c.error ? '<span class="hint" style="margin:0">Rows with problems are skipped. Fix them in the sheet and upload it again if you like.</span>' : ""}
    </div>`;
}

function renderImportDone(data) {
  const made = data.created;
  const rowsHtml = made.map((s) => `<tr><td>${esc(s.name)}</td><td>${esc(s.login)}</td>
      <td>${s.password ? `<code class="temp-pass">${esc(s.password)}</code>` : '<span class="muted">from your sheet</span>'}</td></tr>`).join("");
  $("#import-result").innerHTML = `
    <p class="import-summary"><b>Added ${made.length} ${made.length === 1 ? "student" : "students"}.</b> Hand each one their sign-in details.
      They'll choose their own password the first time they sign in.</p>
    <div class="import-table"><table class="table"><thead><tr><th>Name</th><th>Signs in with</th><th>Temporary password</th></tr></thead><tbody>${rowsHtml}</tbody></table></div>
    <div class="sheet-actions"><button class="primary" id="import-download">Download logins (CSV)</button>
      <span class="hint" style="margin:0">These temporary passwords aren't shown again, so download or copy them now.</span></div>`;
  $("#import-download").addEventListener("click", () =>
    downloadCsv("logins", ["Name", "Signs in with", "Temporary password"], made.map((s) => [s.name, s.login, s.password || "(from your sheet)"])));
}

function downloadCsv(what, header, rowsOut) {
  const cell = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const csv = [header, ...rowsOut].map((r) => r.map(cell).join(",")).join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv" }));  // BOM so Excel reads names correctly
  a.download = `${(ME.cls?.name || "class").replace(/[^\w ,()&-]+/g, "")} ${what}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ------------------------------------------------------------ teacher: sign-in slips for students who haven't signed in yet
function renderSlips() {
  const c = ME.cls;
  if (!c) return;
  const waiting = c.not_signed_in || 0;
  $("#slips-text").innerHTML = waiting
    ? `<b>${waiting} of ${c.students}</b> ${waiting === 1 ? "student hasn't" : "students haven't"} signed in yet.`
    : (c.students ? `All ${c.students} students have signed in and chosen their own passwords.` : "No students in this class yet.");
  $("#slips-btn").disabled = !waiting;
}

$("#slips-btn").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  btn.disabled = true;
  btn.textContent = "Preparing slips…";
  try {
    const { slips } = await api("/api/class/students/slips", { method: "POST" });
    downloadCsv("sign-in slips", ["Name", "Signs in with", "Temporary password"],
      slips.map((s) => [s.name, s.login, s.password]));
    toast(`Slips for ${slips.length} ${slips.length === 1 ? "student" : "students"} downloaded. Give each student only their own line.`);
  } finally {
    btn.textContent = "Download sign-in slips";
    renderSlips();
  }
});

$("#import-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  importFile = e.target.file.files[0];
  if (!importFile) return;
  const btn = $("button", e.target);
  btn.disabled = true;
  try {
    const data = await runImport(false);
    if (data) renderImportPreview(data);
  } finally { btn.disabled = false; }
});
$("#import-result").addEventListener("click", async (e) => {
  if (e.target.id === "import-cancel") { $("#import-result").innerHTML = ""; $("#import-form").reset(); importFile = null; }
  if (e.target.id === "import-confirm") {
    e.target.disabled = true;
    const data = await runImport(true);
    if (!data) { e.target.disabled = false; return; }
    renderImportDone(data);
    $("#import-form").reset();
    ME = await api("/api/me");  // refresh student counts
    toast(`Added ${data.created.length} students to ${ME.cls.name}.`);
  }
});

// ------------------------------------------------------------ first sign-in for imported students
function showPasswordGate() {
  const gate = document.createElement("div");
  gate.className = "gate";
  gate.innerHTML = `<form class="panel gate-box form" id="gate-form">
      <h2>Choose your own password</h2>
      <p class="hint" style="margin-top:-.3rem">Your teacher set up your account with a temporary password. Pick a new one that only you know.</p>
      <label>Temporary password<input name="current" type="password" autocomplete="current-password" required></label>
      <label>New password<input name="new" type="password" autocomplete="new-password" minlength="8" required placeholder="at least 8 characters"></label>
      <label>New password again<input name="again" type="password" autocomplete="new-password" minlength="8" required></label>
      <button class="primary">Save and continue</button>
    </form>`;
  document.body.appendChild(gate);
  $("input", gate).focus();
  $("#gate-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = formData(e.target);
    if (f.new !== f.again) return toast("The two new passwords don't match.");
    await api("/api/auth/password", { method: "POST", body: { current: f.current, new: f.new } });
    ME.user.must_change_password = 0;
    gate.remove();
    toast("Password saved. Welcome to Peer.");
  });
}

const joinLink = () => `${location.origin}/login/student?code=${ME.cls.code}`;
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
    const a = t.assignment;
    const pending = t.kind !== "event" && t.pending_names.length
      ? `<details><summary>${t.pending_names.length} still to ${t.hand_in ? "submit" : "finish"}</summary><p class="muted">${esc(t.pending_names.join(", "))}</p></details>` : "";
    const marks = a ? ` · ${a.marked} marked · out of ${fmtNum(a.max_score)}` : t.markable ? " · marks not set yet" : "";
    const progress = t.hand_in
      ? ` · <b>${t.done_names.length} of ${students}</b> submitted${marks}`
      : t.kind !== "event" ? ` · <b>${t.done_names.length} of ${students}</b> done${marks}` : "";
    return `<li class="${past ? "past" : ""}"><div class="t-main">
        <div class="t-title">${esc(t.title)}${by}</div>
        <div class="t-meta">${esc(t.subject || t.kind)} · ${whenDue(t.due_at)}${progress}</div>
        ${t.details ? `<div class="t-details">${esc(t.details)}</div>` : ""}${pending}
        ${a ? `<button class="small" data-open-sheet="${a.item_id}">${t.mine ? "Review and assign marks" : "See submissions"}</button>`
            : t.markable ? `<button class="small" data-mark-task="${t.id}">Review and assign marks</button>` : ""}</div>
      ${t.can_remove ? `<button class="icon-btn" data-del="c${t.id}" title="Remove for everyone">remove</button>` : ""}</li>`;
  }).join("") || '<li class="muted">Nothing posted yet.</li>';
}
const HAND_IN_KINDS = ["assignment", "project"];
$("#homework-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = formData(e.target);
  const [classId, ...rest] = (data.paper || "").split("|");
  delete data.paper;
  data.subject = rest.join("|");
  if (classId) data.class_id = +classId;
  await api("/api/class/homework", { method: "POST", body: data });
  const done = HAND_IN_KINDS.includes(data.kind) ? "Posted. Students can submit it from their Plan page." : "Posted. It's on everyone's Plan page now.";
  e.target.reset();
  if (data.class_id && ME.cls && data.class_id !== ME.cls.id) {  // a paper in another class: go there to see it
    await api(`/api/teacher/classes/${data.class_id}/switch`, { method: "POST" });
    sessionStorage.setItem("peer-toast", done);
    location.hash = "#tasks/track";
    location.reload();
    return;
  }
  toast(done);
  showSub("tasks", "track");  // show it in the list of posted tasks
});
$("#homework-list").addEventListener("click", async (e) => {
  const sheetId = e.target.dataset.openSheet;
  if (sheetId) { currentSheet = +sheetId; showTab("tasks", "review"); return; }
  const markTask = e.target.dataset.markTask;
  if (markTask) { openMarksFor = +markTask; showTab("tasks", "review"); return; }
  const key = e.target.dataset.del;
  if (!key || !confirm("Remove this for the whole class? Any submissions and marks for it go too.")) return;
  await api(`/api/tasks/${key}`, { method: "DELETE" });
  loadHomework();
});

// ------------------------------------------------------------ teacher: mark sheets
let currentSheet = null;

// Review and Assign Marks: the tasks this teacher created, each with its marks allotment ("Marks out of")
// right in the list. No sheet yet: Marks out of + Create sheet. With one: the allotment (changeable) and
// "Review and assign marks", which opens the sheet on the right. The consolidated marks have their own sub-tab.
const KIND_NAME = { assignment: "Assignment", project: "Project", exam: "Test", event: "Event" };
const START_MAX = { assignment: 10, project: 20, exam: 25 };
let openMarksFor = null;  // a task whose Marks out of to jump to (from Track Submissions)

async function loadMarks() {
  const [{ items: tasks, students }, { items: sheets }] = await Promise.all([api("/api/teacher/homework"), api("/api/teacher/markbook")]);
  const mine = tasks.filter((t) => t.markable);
  const myPapers = ((ME.cls && ME.cls.subjects) || []).filter((x) => x.mine).map((x) => x.name);
  $("#review-tasks").innerHTML = mine.map((t) => {
    const a = t.assignment;
    const count = t.hand_in ? `${t.done_names.length} of ${students} submitted` : `${students} ${students === 1 ? "student" : "students"}`;
    const action = a
      ? `<label class="allot">Marks out of <input class="allot-input" type="number" min="1" max="1000" step="0.5" value="${a.max_score}"
            data-sheet="${a.item_id}" data-was="${a.max_score}" aria-label="Marks out of for ${esc(t.title)}"></label>
         <span class="rt-out muted">${a.marked} of ${students} marked</span>
         <button class="primary small" data-open-sheet="${a.item_id}">Review and assign marks</button>`
      : `<form class="marks-out-of" data-task="${t.id}">
           ${t.subject ? "" : `<label class="allot">Paper<select name="subject" required><option value="" disabled selected>Pick a paper</option>${myPapers.map((n) => `<option>${esc(n)}</option>`).join("")}</select></label>`}
           <label class="allot">Marks out of <input name="max_score" type="number" min="1" max="1000" step="0.5" value="${START_MAX[t.kind] || 10}" required></label>
           <button class="primary small">Create sheet</button>
         </form>`;
    return `<li data-task="${t.id}" class="${a && a.item_id === currentSheet ? "active" : ""}">
      <div class="rt-main"><b>${esc(t.title)}</b>
        <div class="t-meta">${KIND_NAME[t.kind] || esc(t.kind)}${t.subject ? ` · ${esc(t.subject)}` : ""} · ${whenDue(t.due_at)} · ${count}</div></div>
      <div class="rt-action">${action}</div></li>`;
  }).join("") || '<li class="muted">No tasks yet. Post one under <i>Create Task</i>, then come back here to mark it.</li>';

  if (openMarksFor) {
    $(`#review-tasks li[data-task="${openMarksFor}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
    $(`.marks-out-of[data-task="${openMarksFor}"] [name="max_score"]`)?.focus();
    openMarksFor = null;
  } else if (currentSheet && sheets.some((it) => it.id === currentSheet)) openSheet(currentSheet);
}

$("#review-tasks").addEventListener("click", (e) => {
  const sheetId = e.target.dataset.openSheet;
  if (sheetId) openSheet(+sheetId, true);
});
$("#review-tasks").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const { id } = await api(`/api/teacher/homework/${form.dataset.task}/sheet`, { method: "POST", body: formData(form) });
  currentSheet = id;
  toast("Sheet created. Type each student's marks and save.");
  await loadMarks();
  openSheet(id, true);
});
// changing a task's allotment after its sheet exists
$("#review-tasks").addEventListener("change", async (e) => {
  const input = e.target.closest(".allot-input");
  if (!input) return;
  try {
    await api(`/api/teacher/markbook/${input.dataset.sheet}`, { method: "PATCH", body: { max_score: input.value } });
    input.dataset.was = input.value;
    toast(`Now marked out of ${fmtNum(+input.value)}.`);
    if (currentSheet === +input.dataset.sheet) openSheet(currentSheet);
  } catch { input.value = input.dataset.was; }
});

// Consolidated Mark Sheet (its own sub-tab): a column per task's sheet, a row per student, totals; downloadable in Excel.
// The paper list has only the papers this teacher handles in the class being viewed, one at a time.
async function loadConsolidated() {
  const sel = $("#cons-paper");
  const papers = ((ME.cls && ME.cls.subjects) || []).filter((x) => x.mine).map((x) => x.name);
  const keep = sel.value;
  sel.innerHTML = papers.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  sel.hidden = $("#cons-download").hidden = !papers.length;
  if (!papers.length) {
    $("#consolidated").innerHTML = '<p class="muted">You don\'t handle any papers in this class yet. Add them under <i>Subjects handled</i>.</p>';
    return;
  }
  sel.value = papers.includes(keep) ? keep : papers[0];
  const c = await api(`/api/teacher/marks/consolidated?paper=${encodeURIComponent(sel.value)}`);
  $("#cons-download").href = `/api/teacher/marks/consolidated.xlsx?paper=${encodeURIComponent(sel.value)}`;
  if (!c.columns.length) {
    $("#consolidated").innerHTML = '<p class="muted">No mark sheets for this paper yet. Create one for a task under <i>Review and Assign Marks</i>.</p>';
    return;
  }
  const cell = (v) => (v == null ? '<span class="muted">–</span>' : fmtNum(v));
  $("#consolidated").innerHTML = `<div class="cons-scroll"><table class="table cons-table">
    <thead><tr><th class="sticky">Student</th>${c.columns.map((col) => `<th class="num" title="${esc(col.kind_label)} · ${esc(col.subject)}">
        <span class="cons-title">${esc(col.title)}</span><small>${esc(col.kind_label)} · out of ${fmtNum(col.max_score)}</small></th>`).join("")}
      <th class="num">Total</th><th class="num">%</th></tr></thead>
    <tbody>${c.students.map((st) => `<tr><td class="sticky"><b>${esc(st.name)}</b></td>
        ${c.columns.map((col) => `<td class="num">${cell(st.marks[col.id])}</td>`).join("")}
        <td class="num"><b>${fmtNum(st.total)}</b> <span class="muted">/ ${fmtNum(c.out_of)}</span></td>
        <td class="num">${st.percent == null ? "–" : fmtNum(st.percent) + "%"}</td></tr>`).join("")
      || `<tr><td colspan="${c.columns.length + 3}" class="muted">No students in this class yet.</td></tr>`}</tbody>
  </table></div>`;
}
$("#cons-paper").addEventListener("change", loadConsolidated);

async function openSheet(id, reveal = false) {
  currentSheet = id;
  $$("#review-tasks li").forEach((li) => li.classList.toggle("active", !!$(`[data-open-sheet="${id}"]`, li)));
  const { item, students, due_at } = await api(`/api/teacher/markbook/${id}`);
  const max = fmtNum(item.max_score);
  const isAssignment = !!item.class_task_id && ["assignment", "project"].includes(item.kind);  // show what was submitted
  const ofTask = !!item.class_task_id;  // a task's sheet goes when the task is removed, not on its own
  const handIn = (s) => {
    const sub = s.submission;
    if (!sub) return '<span class="muted">not submitted</span>';
    return `<span>${fmtDate(sub.submitted_at)}${sub.late ? ' <span class="badge overdue">late</span>' : ""}</span>
      ${sub.file_name ? `<div><a href="/api/submissions/${sub.id}/file">${esc(sub.file_name)}</a> <span class="muted">${fmtSize(sub.file_size)}</span></div>` : ""}
      ${sub.body ? `<details><summary>Answer</summary><p class="answer">${esc(sub.body)}</p></details>` : ""}`;
  };
  const cell = (s) => item.mine
    ? `<td class="num"><input class="mark-input" type="number" inputmode="decimal" min="0" max="${item.max_score}" step="0.5" data-user="${s.id}"
          value="${s.score ?? ""}" aria-label="Marks for ${esc(s.name)}"> <span class="muted">/ ${max}</span></td>
       <td><input class="remarks-input" data-user="${s.id}" value="${esc(s.remarks)}" placeholder="Remarks (optional)" aria-label="Remarks for ${esc(s.name)}"></td>`
    : `<td class="num">${s.score == null ? "–" : `<b>${fmtNum(s.score)}</b> / ${max}`}</td><td class="remarks-cell">${esc(s.remarks)}</td>`;
  $("#sheet").innerHTML = `
    <div class="panel-head"><h2>${esc(item.title)}</h2>
      <span class="sheet-tools"><a class="button-link small" href="/api/teacher/markbook/${id}.xlsx">Download Excel</a>
      ${item.mine && !ofTask ? '<button class="link" id="delete-sheet">Delete sheet</button>' : ""}</span></div>
    <p class="hint" style="margin-top:-.4rem">${esc(item.kind_label)} · ${esc(item.subject)} · out of ${max}${ofTask && due_at ? ` · due ${fmtDate(due_at)}` : ""}
      ${item.mine ? "" : ` · marked by ${esc(item.teacher_name || "another teacher")}, so you can only look`}</p>
    ${students.length ? `<form id="marks-form">
      <table class="table marks-table">
        <thead><tr><th>Student</th>${isAssignment ? "<th>Submitted</th>" : ""}<th class="num">Marks</th><th>Remarks</th></tr></thead>
        <tbody>${students.map((s) => `<tr><td><b>${esc(s.name)}</b></td>${isAssignment ? `<td class="handin-cell">${handIn(s)}</td>` : ""}${cell(s)}</tr>`).join("")}</tbody>
      </table>
      ${item.mine ? `<div class="sheet-actions"><button class="primary">Save marks</button>
        <span class="hint" style="margin:0">Leave a box empty for absent or not marked yet. Students see their marks once you save.</span></div>` : ""}
    </form>` : '<p class="muted">No students in this class yet.</p>'}`;
  if (reveal) $("#sheet").scrollIntoView({ block: "start", behavior: "smooth" });
  if (!item.mine) return;
  $("#marks-form")?.addEventListener("submit", async (e) => {  // no form while the class has no students
    e.preventDefault();
    const marks = $$(".mark-input", e.target).map((inp) => ({
      user_id: +inp.dataset.user, score: inp.value.trim(),
      remarks: $(`.remarks-input[data-user="${inp.dataset.user}"]`, e.target).value,
    }));
    const btn = $("button.primary", e.target);
    btn.disabled = true;
    try {
      await api(`/api/teacher/markbook/${id}/marks`, { method: "PUT", body: { marks } });
      toast("Saved. Students can see their marks now.");
      loadMarks();
    } finally { btn.disabled = false; }
  });
  // Enter moves down the marks column, like a spreadsheet
  $$(".mark-input").forEach((inp, i, all) => inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); (all[i + 1] || $("#marks-form button.primary")).focus(); }
  }));
  $("#delete-sheet")?.addEventListener("click", async () => {
    if (!confirm(`Delete "${item.title}" and every mark on it? Students will no longer see these marks.`)) return;
    await api(`/api/teacher/markbook/${id}`, { method: "DELETE" });
    currentSheet = null;
    $("#sheet").innerHTML = '<p class="muted sheet-empty">Sheet deleted.</p>';
    loadMarks();
  });
}


// ------------------------------------------------------------ boot
document.addEventListener("touchstart", () => {}, { passive: true });  // lets iOS show :active press states

(async function boot() {
  $("#today-date").textContent = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
  ME = await api("/api/me");
  try { localStorage.setItem("peer-role", ME.user.role); } catch {}
  if (ME.user.must_change_password) showPasswordGate();  // accounts a teacher created: pick your own password first
  applyRole();
  renderSubjects();
  renderTimer();
  const loads = [loadStatus(), loadProfile()];
  if (!isTeacher()) loads.push(loadChat(), loadDashboard(true));
  await Promise.all(loads);
  showTab(location.hash.slice(1) || (isTeacher() ? "class" : "chat"));
  // follow links that only change the #part (e.g. #tasks/track), like notification links
  addEventListener("hashchange", () => showTab(location.hash.slice(1)));
  if (sessionStorage.getItem("peer-new-teacher")) {
    sessionStorage.removeItem("peer-new-teacher");
    toast(`Welcome, ${ME.user.name}. Start your first class: pick the semester and tick the papers you teach.`);
  }
  const flash = sessionStorage.getItem("peer-flash");  // said after a reload: "Deleted ...", "You've joined ..."
  if (flash) { sessionStorage.removeItem("peer-flash"); toast(flash); }
  const later = sessionStorage.getItem("peer-toast");
  if (later) {  // e.g. posted a task to another class, then switched to it
    sessionStorage.removeItem("peer-toast");
    toast(`${later} You're now viewing ${ME.cls?.name}.`);
  }
  const newCode = sessionStorage.getItem("peer-new-class-code");
  if (newCode) {
    sessionStorage.removeItem("peer-new-class-code");
    toast(`Your class is ready. Students join with the code ${newCode}.`);
  }
  try { await setupPush(); } catch (e) { console.warn("push", e); }  // refresh token if already allowed
  if (canNotify()) serviceWorker().catch(() => {});  // ready in advance, so a notification can show at once
  if (isIOS && !isHomeScreenApp) $("#ios-home-hint").hidden = false;  // iPhone in Safari: no notifications there
  if (!isTeacher()) {
    const resumed = !ME.user.must_change_password && resumeAway();  // the phone closed Peer while they were away
    if (!ME.user.must_change_password) {  // after the page settles: the welcome, then anything new from teachers
      setTimeout(async () => { try { if (!resumed) await welcomeNote(); } catch {} checkNewTasks().catch(() => {}); }, 700);
    }
    checkReminders();
    refreshLeaving();
    setInterval(checkReminders, 60e3);
    setInterval(() => { if (!ME.user.must_change_password) checkNewTasks().catch(() => {}); }, 60e3);
    setInterval(loadDashboard, 5 * 60e3);
  }
})();
