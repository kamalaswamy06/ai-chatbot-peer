const $ = (s) => document.querySelector(s);

function minutes(sec) {
  const m = Math.round(sec / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}
const pad = (n) => String(n).padStart(2, "0");
const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };

function browserName() {
  const ua = navigator.userAgent;
  return ua.includes("Edg/") ? "Microsoft Edge" : ua.includes("OPR/") ? "Opera" : ua.includes("Chrome/") ? "Chrome" : "Browser";
}

async function render() {
  const [st, list] = await Promise.all([
    chrome.storage.local.get(["token", "server", "linkedAs", "days", "paused", "problem", "lastSent"]),
    fetch(chrome.runtime.getURL("sites.json")).then((r) => r.json()),
  ]);
  const label = Object.fromEntries(list.sites.map((s) => [s.domain, s.label]));
  $("#site-list").textContent = [...new Set(list.sites.map((s) => s.label))].join(", ");
  $("#unlinked").hidden = !!st.token;
  $("#linked").hidden = !st.token;
  $("#problem").hidden = !st.problem;
  $("#problem").textContent = st.problem || "";
  $("#link-form").server.value = $("#link-form").server.value || st.server || "http://127.0.0.1:5000";
  if (!st.token) { $("#status").textContent = "Not linked yet"; return; }
  $("#status").textContent = `Linked to Peer as ${st.linkedAs || "you"}` + (st.paused ? " · paused" : "");
  const totals = (st.days || {})[today()] || {};
  const bySite = {};
  for (const [domain, sec] of Object.entries(totals)) bySite[label[domain] || domain] = (bySite[label[domain] || domain] || 0) + sec;
  const rowsOut = Object.entries(bySite).sort((a, b) => b[1] - a[1]).filter(([, s]) => s >= 30);
  $("#today-total").textContent = minutes(Object.values(totals).reduce((a, b) => a + b, 0));
  $("#today-sites").innerHTML = "";
  for (const [name, sec] of rowsOut) {
    const li = document.createElement("li");
    li.innerHTML = "<span></span><b></b>";
    li.firstChild.textContent = name;
    li.lastChild.textContent = minutes(sec);
    $("#today-sites").append(li);
  }
  if (!rowsOut.length) $("#today-sites").innerHTML = '<li class="muted">Nothing yet today. Nice.</li>';
  $("#paused").checked = !!st.paused;
}

$("#link-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const server = e.target.server.value.trim().replace(/\/+$/, "");
  const btn = e.target.querySelector("button");
  btn.disabled = true;
  try {
    const res = await fetch(`${server}/api/ext/link`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: e.target.code.value, browser: browserName() }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "That didn't work. Check the code and try again.");
    await chrome.storage.local.set({ token: data.token, linkedAs: data.name, server, problem: null, dirty: [today()] });
    chrome.runtime.sendMessage("peer-refresh");
  } catch (err) {
    await chrome.storage.local.set({ problem: err.message.includes("fetch") ? `Couldn't reach Peer at ${server}. Is the address right?` : err.message });
  }
  btn.disabled = false;
  render();
});

$("#paused").addEventListener("change", async (e) => {
  await chrome.storage.local.set({ paused: e.target.checked });
  chrome.runtime.sendMessage("peer-refresh");
  render();
});

$("#open-peer").addEventListener("click", async () => {
  const { server } = await chrome.storage.local.get("server");
  chrome.tabs.create({ url: `${server}/#focus` });
});

$("#unlink").addEventListener("click", async () => {
  if (!confirm("Unlink this browser from Peer? It stops counting and sending.")) return;
  const { server, token } = await chrome.storage.local.get(["server", "token"]);
  try { await fetch(`${server}/api/ext/unlink`, { method: "POST", headers: { Authorization: `Bearer ${token}` } }); } catch {}
  await chrome.storage.local.set({ token: null, linkedAs: null, problem: null });
  render();
});

chrome.runtime.sendMessage("peer-refresh", () => render());
render();
