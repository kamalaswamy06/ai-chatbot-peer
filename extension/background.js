// Peer Focus: counts time on the social media, video and game sites in sites.json and sends the
// daily totals to Peer, which answers with a supportive nudge when it's time to get back to work.
//
// What it can see: only tabs on the sites in sites.json (manifest host_permissions). For every
// other tab the browser doesn't even tell it the address. It never reads page contents.
//
// Time counts only while one of those sites is the active tab of the focused browser window and
// the student is at the computer (or the tab is playing sound, e.g. a video). Totals are kept per
// day in chrome.storage.local and sent once a minute.

const MAX_GAP_MS = 90 * 1000;   // never count more than this between two checks (sleep, closed lid)
const IDLE_SECONDS = 60;        // no keyboard/mouse for this long = away, unless the tab plays sound
const KEEP_DAYS = 8;            // local history kept for the popup
const DEFAULT_SERVER = "http://127.0.0.1:5000";

let SITES = null;
async function sites() {
  if (!SITES) SITES = (await (await fetch(chrome.runtime.getURL("sites.json"))).json()).sites;
  return SITES;
}

function siteFor(url, list) {
  let host;
  try { host = new URL(url).hostname.toLowerCase(); } catch { return null; }
  return list.find((s) => host === s.domain || host.endsWith("." + s.domain)) || null;
}

const pad = (n) => String(n).padStart(2, "0");
function localDay(ms) {
  const d = new Date(ms);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

// Everything that touches the stored totals runs one at a time.
let chain = Promise.resolve();
function serial(fn) {
  chain = chain.then(fn, fn).catch((e) => console.warn("Peer Focus:", e));
  return chain;
}

// The listed site in the active tab of the focused browser window, or null.
async function siteInFront() {
  let win;
  try { win = await chrome.windows.getLastFocused(); } catch { return null; }
  if (!win || !win.focused) return null;                      // another app is in front
  const [tab] = await chrome.tabs.query({ active: true, windowId: win.id });
  if (!tab || !tab.url) return null;                          // not one of our sites: no address given
  const site = siteFor(tab.url, await sites());
  return site ? { domain: site.domain, audible: !!tab.audible } : null;
}

// Whether time on that site counts right now: not paused, screen not locked, and the student is at
// the computer (or the tab is playing sound, like a video).
async function counting(front, paused) {
  if (!front || paused) return false;
  const state = await chrome.idle.queryState(IDLE_SECONDS);
  return state === "active" || (state === "idle" && front.audible);
}

// Close the running stretch (add its time to today's total) and start the next one.
async function tick() {
  const now = Date.now();
  const st = await chrome.storage.local.get(["current", "days", "dirty", "lastFront", "paused"]);
  const days = st.days || {};
  const dirty = new Set(st.dirty || []);
  if (st.current && st.current.site) {
    const spent = Math.min(Math.max(now - st.current.since, 0), MAX_GAP_MS) / 1000;
    if (spent > 0) {
      const day = localDay(now);
      days[day] = days[day] || {};
      days[day][st.current.site] = (days[day][st.current.site] || 0) + spent;
      dirty.add(day);
    }
  }
  const keep = Object.keys(days).sort().slice(-KEEP_DAYS);
  for (const d of Object.keys(days)) if (!keep.includes(d)) delete days[d];
  const front = await siteInFront();
  const site = (await counting(front, st.paused)) ? front.domain : null;
  await chrome.storage.local.set({ current: site ? { site, since: now } : null, lastFront: front ? front.domain : null,
                                   days, dirty: [...dirty].filter((d) => days[d]) });
  // Every switch onto one of the sites (from another tab, another site, or another app) gets a heads-up.
  // Staying on it (the minute check, a reload, a second tab of the same site, coming back from idle) doesn't.
  if (front && front.domain !== st.lastFront && !st.paused) await arrived(front.domain, now);
}

// A kind heads-up the moment the student switches to a distracting site. Peer writes it (it knows
// what work is waiting); without Peer the extension says something simpler itself.
async function arrived(site, now) {
  const st = await chrome.storage.local.get(["token", "server"]);
  let n;
  if (st.token && st.server) {
    try {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), 5000);
      const res = await fetch(`${st.server}/api/ext/arrive`, {
        method: "POST", signal: ctl.signal,
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${st.token}` },
        body: JSON.stringify({ site, day: localDay(now) }),
      });
      clearTimeout(timer);
      if (res.ok) n = (await res.json()).nudge;
    } catch {}                                                     // Peer unreachable: say it ourselves
  }
  if (!n) n = await offlineArrival(site);
  await nudge(n, st.server || DEFAULT_SERVER, true);
}

async function offlineArrival(site) {
  const s = (await sites()).find((x) => x.domain === site) || { label: site, category: "social" };
  const kind = { social: "social media", video: "a video site", gaming: "a game site" }[s.category] || "a distracting site";
  return {
    title: `Switching to ${s.label}?`,
    body: `${s.label} is ${kind}, and it can pull you away from your studies. Finish what you were working on first, then take a short break.`,
    url: "/#planner",
  };
}

// Send changed days to Peer. Peer may answer with a nudge to show.
async function send() {
  const st = await chrome.storage.local.get(["token", "server", "days", "dirty"]);
  if (!st.token || !st.server || !(st.dirty || []).length) return;
  const sent = [];
  for (const day of st.dirty) {
    const totals = (st.days || {})[day] || {};
    const body = { day, sites: Object.entries(totals).map(([site, seconds]) => ({ site, seconds: Math.round(seconds) })) };
    let res;
    try {
      res = await fetch(`${st.server}/api/ext/usage`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${st.token}` },
        body: JSON.stringify(body),
      });
    } catch { break; }                                          // offline or Peer not running: try next minute
    if (res.status === 401) {
      await chrome.storage.local.set({ token: null, linkedAs: null,
        problem: "Peer unlinked this browser. Link it again from the Focus page in Peer." });
      return;
    }
    if (!res.ok) break;
    sent.push(day);
    const data = await res.json().catch(() => ({}));
    if (data.nudge) await nudge(data.nudge, st.server);
  }
  if (sent.length) {
    const now = await chrome.storage.local.get("dirty");
    await chrome.storage.local.set({ dirty: (now.dirty || []).filter((d) => !sent.includes(d)), lastSent: Date.now(), problem: null });
  }
}

async function nudge(n, server, withButtons = false) {
  const url = server + (n.url || "/#focus");
  await chrome.notifications.create(`peer|${Date.now()}|${url}`, {
    type: "basic", iconUrl: "icons/icon128.png", title: n.title, message: n.body, priority: 1,
    ...(withButtons ? { buttons: [{ title: "Back to studying" }] } : {}),
  });
}

const urlOf = (id) => id.split("|").slice(2).join("|");
chrome.notifications.onClicked.addListener((id) => {
  if (urlOf(id)) chrome.tabs.create({ url: urlOf(id) });
  chrome.notifications.clear(id);
});
chrome.notifications.onButtonClicked.addListener((id) => {   // "Back to studying": open Peer on the work
  if (urlOf(id)) chrome.tabs.create({ url: urlOf(id) });
  chrome.notifications.clear(id);
});

function everyMinute() {
  chrome.alarms.create("peer-tick", { periodInMinutes: 1 });
  chrome.idle.setDetectionInterval(IDLE_SECONDS);
}
chrome.runtime.onInstalled.addListener(async () => {
  everyMinute();
  const { server } = await chrome.storage.local.get("server");
  if (!server) {  // the copy downloaded from Peer knows where Peer is
    let found = DEFAULT_SERVER;
    try { found = (await (await fetch(chrome.runtime.getURL("config.json"))).json()).server || found; } catch {}
    await chrome.storage.local.set({ server: found });
  }
});
chrome.runtime.onStartup.addListener(everyMinute);
chrome.alarms.onAlarm.addListener((a) => { if (a.name === "peer-tick") serial(async () => { await tick(); await send(); }); });

// Anything that can change what's in front: re-check straight away.
const recheck = () => serial(tick);
chrome.tabs.onActivated.addListener(recheck);
chrome.tabs.onUpdated.addListener((_id, change) => { if (change.url || change.audible !== undefined || change.status === "complete") recheck(); });
chrome.tabs.onRemoved.addListener(recheck);
chrome.windows.onFocusChanged.addListener(recheck);
chrome.idle.onStateChanged.addListener(recheck);

// The popup asks for a fresh count and an immediate send.
chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg === "peer-refresh") serial(async () => { await tick(); await send(); }).then(() => reply(true));
  return true;
});
