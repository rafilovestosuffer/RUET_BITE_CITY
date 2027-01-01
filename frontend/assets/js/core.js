// The base every view uses: element builder, session, API client, formatting, live refresh.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  add(el, children);
  return el;
}
export function add(el, ...children) {
  for (const c of children.flat(Infinity)) if (c != null && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
  return el;
}

/** Replace what is inside `el`; empty parts (null, false) are left out. */
export function fill(el, ...children) { el.replaceChildren(); return add(el, children); }

export const BANKS = { BCB: "Byte City Bank", DOEL: "Doel Wallet", NEON: "Neon Bank", OHB: "Old Harbour Bank", SKY: "Skyline Bank" };

// ---- session ------------------------------------------------------------------------------------------
// "Remember me" keeps the sign-in in localStorage; otherwise it lives only in this tab. The demo always lives in the tab,
// so trying it never replaces a real sign-in. The server checks every request; nothing here is a security boundary.
const read = key => sessionStorage.getItem(key) ?? localStorage.getItem(key);
const parse = text => { try { return JSON.parse(text || "null"); } catch { return null; } };
export const session = {
  token: read("gh_token") || "",
  user: parse(read("gh_user")),
  run: read("gh_run") || "",
  /** False until a run (or "All runs") was chosen in this tab: the panels then open on the live or the newest run. */
  get runPicked() { return sessionStorage.getItem("gh_run") !== null; },
  demo: sessionStorage.getItem("gh_demo") === "1",
  set(token, user, { remember = false, demo = false } = {}) {
    this.clear();
    Object.assign(this, { token, user, demo, run: "" });
    const store = remember && !demo ? localStorage : sessionStorage;
    store.setItem("gh_token", token); store.setItem("gh_user", JSON.stringify(user));
    if (demo) sessionStorage.setItem("gh_demo", "1");
  },
  setRun(run) { this.run = run; sessionStorage.setItem("gh_run", run); },
  clear() {
    for (const k of ["gh_token", "gh_user", "gh_run", "gh_demo"]) { sessionStorage.removeItem(k); if (!this.demo) localStorage.removeItem(k); }
    Object.assign(this, { token: "", user: null, run: "", demo: false });
  },
};
export const isAdmin = () => session.user?.role === "admin";

/** Small per-person settings that only change this browser's view. */
export const prefs = {
  key: name => `gh_pref_${session.demo ? "demo_" : ""}${session.user?.email || ""}_${name}`,
  get(name, fallback) { return parse(localStorage.getItem(this.key(name))) ?? fallback; },
  set(name, value) { localStorage.setItem(this.key(name), JSON.stringify(value)); },
};

// ---- API ------------------------------------------------------------------------------------------------
export class ApiError extends Error { constructor(message, status) { super(message); this.status = status; } }

export async function api(path, { method = "GET", body } = {}) {
  if (session.demo) { const { demoApi } = await import("./demo.js"); return demoApi(path, { method, body }); }
  let r;
  try {
    r = await fetch("/api" + path, {
      method,
      headers: { "Content-Type": "application/json", ...(session.token ? { Authorization: "Bearer " + session.token } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch { throw new ApiError("The service did not answer. Check the connection and try again.", 0); }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && session.token) { session.clear(); location.hash = "#/login"; }
  if (!r.ok) throw new ApiError(typeof data.detail === "string" ? data.detail : data.error || `The request failed (${r.status}).`, r.status);
  return data;
}
export const runQuery = () => (session.run ? "?run=" + encodeURIComponent(session.run) : "");

// ---- formatting -------------------------------------------------------------------------------------------
export const count = n => Number(n || 0).toLocaleString("en-US");
export const taka = n => (n == null ? "–" : count(n) + " Tk");
export const usd = n => { const v = Number(n || 0); return "$" + v.toFixed(v && v < 0.1 ? 4 : 2); };
export const clock = iso => (iso ? String(iso).slice(11, 16) : "");
export const day = iso => (iso ? new Date(String(iso).slice(0, 10) + "T00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "–");
export const ago = ts => {
  const s = Math.max(0, Date.now() / 1000 - ts);
  return s < 60 ? "just now" : s < 5400 ? Math.round(s / 60) + " min ago" : s < 129600 ? Math.round(s / 3600) + " h ago" : Math.round(s / 86400) + " days ago";
};
/** HOW_IT_HAPPENED -> how it happened; outcomes in capitals -> plain words. Ids such as TX-5101 stay as they are. */
export const plain = text => String(text ?? "").replace(/\b[A-Z]{2,}(?:_[A-Z]+)+\b/g, w => w.replaceAll("_", " ").toLowerCase())
  .replace(/\b(RECOVERED|PARTIAL|LOST|REJECTED|DUPLICATE|RELEASED|THEFT|RELEASE|TEMPORARY|PERMANENT)\b/g, w => w.toLowerCase());
export const sentence = text => { const t = plain(text); return t.charAt(0).toUpperCase() + t.slice(1); };
export const runName = key => String(key || "").split(":")[1] || key || "library";
/** The run a reviewer most likely wants: the live one, else the newest, and first those of the city connection set now. */
export const bestRun = list => { const mine = list.filter(r => r.current !== false), of = l => l.find(r => r.status === "RUNNING"); return of(mine) || of(list) || mine[0] || list[0] || null; };
/** When our service first heard of a run, in the viewer's own time: "11:02" today, "31 Dec, 23:10" before. */
export const wallTime = ts => { if (!ts) return ""; const d = new Date(ts * 1000), t = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }); return d.toDateString() === new Date().toDateString() ? t : `${d.toLocaleDateString("en-GB", { day: "numeric", month: "short" })}, ${t}`; };
export const caseHref = c => `#/${isAdmin() ? "admin" : "portal"}/cases/${encodeURIComponent(c.run_key)}/${encodeURIComponent(c.case_id)}`;

// ---- live data ----------------------------------------------------------------------------------------------
/** One page on screen. Leaving it stops its timers and ignores answers that arrive late. */
export class Page {
  constructor(root) { this.root = root; this.alive = true; this.timers = []; }
  leave() { this.alive = false; this.timers.forEach(clearInterval); }

  /** Load, draw, and load again every `ms`. Draws only when the data changed, and never under an open dialog. */
  live(target, load, draw, ms = 4000) {
    let last = null, busy = false;
    const note = h("div", { class: "note warn", role: "status" }, "Connection lost. Showing the last data received; trying again.");
    const run = async force => {
      if (busy && !force) return;
      busy = true;
      try {
        const data = await load();
        if (!this.alive) return;
        note.remove();
        const text = JSON.stringify(data);
        if (force || text !== last) { last = text; draw(data); }
      } catch (e) {
        if (!this.alive) return;
        if (last != null && e.status !== 403) { if (!note.isConnected) target.before(note); } else { last = null; fill(target, failure(e, () => run(true))); }
      } finally { busy = false; }
    };
    fill(target, h("div", { class: "loading", role: "status" }, h("span", { class: "sr" }, "Loading"), h("i"), h("i"), h("i")));
    if (ms) this.timers.push(setInterval(() => { if (!document.hidden && !document.querySelector("dialog[open]")) run(); }, ms));
    return { now: () => run(true), first: run(true) };
  }
}

export function failure(error, retry) {
  const denied = error.status === 403;
  return h("div", { class: "state" }, h("h2", {}, denied ? "You cannot open this" : "This did not load"), h("p", {}, error.message),
    denied ? h("a", { class: "btn", href: isAdmin() ? "#/admin" : "#/portal" }, "Go to overview") : retry ? h("button", { class: "btn", onclick: retry }, "Try again") : null);
}
