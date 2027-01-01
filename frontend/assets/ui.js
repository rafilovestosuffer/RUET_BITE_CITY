// Small helpers shared by every view: element builder, API calls, formatting.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "html") el.innerHTML = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) if (c != null && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
  return el;
}

export const session = {
  token: localStorage.getItem("gh_token") || "",
  user: JSON.parse(localStorage.getItem("gh_user") || "null"),
  run: localStorage.getItem("gh_run") || "",
  set(token, user) { this.token = token; this.user = user; localStorage.setItem("gh_token", token); localStorage.setItem("gh_user", JSON.stringify(user)); },
  clear() { this.token = ""; this.user = null; localStorage.removeItem("gh_token"); localStorage.removeItem("gh_user"); },
};

export async function api(path, { method = "GET", body } = {}) {
  const r = await fetch("/api" + path, {
    method,
    headers: { "Content-Type": "application/json", ...(session.token ? { Authorization: "Bearer " + session.token } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && session.token) { session.clear(); location.hash = "#/login"; }
  if (!r.ok) throw new Error(data.detail || data.error || "Request failed (" + r.status + ")");
  return data;
}

export const taka = n => (n == null ? "-" : Number(n).toLocaleString("en-US") + " Tk");
export const usd = n => "$" + Number(n || 0).toFixed(5);
export const clock = iso => (iso ? String(iso).slice(11, 16) : "");
export const ago = ts => { const s = Math.max(0, Date.now() / 1000 - ts); return s < 90 ? Math.round(s) + " s ago" : s < 5400 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago"; };
export const runQuery = () => (session.run ? "?run=" + encodeURIComponent(session.run) : "");

const OUTCOME_CLASS = { RECOVERED: "good", PARTIAL: "warn", LOST: "bad", REJECTED: "", DUPLICATE: "", RELEASED: "good", RELEASE_REFUSED: "warn", UNFINISHED: "bad" };
export function outcomeChip(c) {
  if (c.status === "OPEN") return h("span", { class: "chip info" }, "open");
  return h("span", { class: "chip " + (OUTCOME_CLASS[c.outcome] || "") }, (c.outcome || "closed").toLowerCase().replace("_", " "));
}
export const chip = (text, cls = "") => h("span", { class: "chip " + cls }, text);
export const bankChips = banks => (banks || []).map(b => chip(b, "brand"));

export function table(headers, rows, onRow) {
  return h("table", {},
    h("thead", {}, h("tr", {}, headers.map(x => h("th", { class: typeof x === "object" ? x.cls : "" }, typeof x === "object" ? x.t : x)))),
    h("tbody", {}, rows.length ? rows.map(r => h("tr", { class: onRow ? "click" : "", onclick: onRow ? () => onRow(r.data) : null },
      r.cells.map(c => h("td", { class: c && c.num ? "num" : "" }, c && c.num ? c.v : c)))) : h("tr", {}, h("td", { colspan: headers.length, class: "soft" }, "Nothing yet."))));
}
export const num = v => ({ num: true, v });
