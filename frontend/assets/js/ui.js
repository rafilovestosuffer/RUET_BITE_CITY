// Shared components: badges, tables, filters, dialogs, toasts, menus, tabs, money bar.
import { h, fill, add, BANKS, count, taka, prefs } from "./core.js";
import { icon } from "./icons.js";

export const btn = (label, onclick, { kind = "", name, small, ...attrs } = {}) =>
  h("button", { type: "button", class: `btn ${kind} ${small ? "small" : ""}`, onclick, ...attrs }, name ? icon(name, 16) : null, label);
export const badge = (text, tone = "", name) => h("span", { class: "badge " + tone }, name ? icon(name, 13) : null, text);
export const bankTags = ids => h("span", { class: "tags" }, [...new Set(ids || [])].map(b => h("span", { class: "bank", title: BANKS[b] || b }, b)));
/** title: text, or [text, icon name, element for the right side of the header] */
export const panel = (title, ...body) => {
  const [text, name, side] = Array.isArray(title) ? title : [title];
  return h("section", { class: "panel" }, text ? h("header", {}, h("h2", {}, name ? icon(name, 18) : null, text), side) : null, body);
};
/** A list page: search and filters on top of the table they belong to, in one panel. */
export const listPanel = (toolbar, body, tabbed) => h("section", { class: "panel list" + (tabbed ? " tabbed" : "") }, toolbar, body);
export const more = (text, href) => h("a", { class: "more", href }, text, icon("chevron-right", 14));
export const padded = (...c) => h("div", { class: "pad" }, c);
export const empty = (title, text, action) => h("div", { class: "state" }, h("span", { class: "state-ico" }, icon("inbox", 20)), h("h3", {}, title), text ? h("p", {}, text) : null, action);
export const field = (label, control, hint) => h("label", { class: "field" }, h("span", {}, label), control, hint ? h("small", {}, hint) : null);
export const facts = rows => h("dl", { class: "facts" }, rows.filter(Boolean).map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))));
/** Key figures as cards: { label, value, hint, name (icon), tone, href, chart }. Only numbers the service really has. */
export const kpis = (...items) => h("div", { class: "kpis" }, items.filter(Boolean).map(({ label, value, hint, name, tone = "", href, chart }) =>
  h(href ? "a" : "div", { href, class: "kpi " + tone }, h("span", { class: "kpi-ico" }, icon(name, 20)), h("span", { class: "kpi-label" }, label), h("b", {}, value), h("span", { class: "kpi-foot" }, h("span", { class: "kpi-hint" }, hint || ""), chart || null))));

// ---- what a case or a freeze is called --------------------------------------------------------------------
const OUTCOME = { RECOVERED: ["Recovered", "good"], PARTIAL: ["Partly recovered", "warn"], LOST: ["Lost", "bad"], REJECTED: ["Not a theft", ""], DUPLICATE: ["Duplicate", ""],
  RELEASED: ["Freeze lifted", "good"], RELEASE_REFUSED: ["Release refused", "warn"], UNFINISHED: ["Unfinished", "bad"] };
export const outcomeName = c => c.status === "OPEN" ? "Open" : (OUTCOME[c.outcome] || [c.outcome || "Closed"])[0];
export const caseBadge = c => c.status === "OPEN" ? badge("Open", "open") : badge(outcomeName(c), (OUTCOME[c.outcome] || [])[1]);
export const kindName = k => ({ THEFT: "Theft report", RELEASE: "Release request" }[k] || String(k || "Case").toLowerCase().replaceAll("_", " "));

/** Priority is worked out here from stored facts; the service keeps no risk score. */
export const PRIORITY_RULE = "High: the service marked the case urgent and some of the money is not frozen yet (for an officer: at their own bank). Medium: money is held only by a temporary freeze or is being watched, or something is unsure. Low: any other open case. Closed cases have no priority.";
export const priority = c => c.status !== "OPEN" ? "" : c.urgent && c.at_risk > 0 ? "High" : c.at_risk > 0 || c.temporary || c.unsure ? "Medium" : "Low";
export const priorityBadge = c => { const p = priority(c); return p ? badge(p, { High: "bad", Medium: "warn", Low: "" }[p], p === "High" ? "triangle-alert" : null) : h("span", { class: "soft" }, "–"); };

const FREEZE = { ACTIVE: ["In force", "good"], STARTING: ["Accepted, starting", "pending"], UNDER_REVIEW: ["Under review", "warn"], RELEASED: ["Lifted", ""], EXPIRED: ["Ended", ""], ENDED: ["Ended", ""],
  REQUESTED: ["Requested, no answer yet", "pending"], APPROVAL: ["Waiting for bank approval", "pending"], REJECTED: ["Rejected by the bank", "bad"], APPROVED: ["Approved", "good"], REFUSED: ["Approval refused", "bad"] };
export const freezeBadge = s => badge(...(FREEZE[s] || [String(s || "").toLowerCase().replaceAll("_", " "), ""]));
export const freezeKind = k => badge(k === "PERMANENT" ? "Permanent" : k === "TEMPORARY" ? "Temporary" : k || "–", k === "TEMPORARY" ? "warn" : "");

/** Where the stolen money is now. The one element every case and both overviews share. */
export function moneyBar({ stolen, frozen, cash, open = true }, { compact } = {}) {
  const rest = Math.max(stolen - frozen - cash, 0), parts = [["frozen", frozen, "frozen"], ["risk", rest, open ? "not frozen yet" : "not recovered"], ["cash", cash, "taken as cash"]];
  return h("div", { class: "money" + (compact ? " compact" : "") },
    h("div", { class: "bar", role: "img", "aria-label": `Of ${taka(stolen)} reported stolen: ` + parts.map(([, v, t]) => `${taka(v)} ${t}`).join(", ") },
      stolen ? parts.filter(p => p[1] > 0).map(([k, v]) => h("i", { class: k, style: `flex-grow:${v}` })) : h("i", { class: "none", style: "flex-grow:1" })),
    compact ? null : h("div", { class: "key" }, parts.map(([k, v, t]) => h("span", { class: v ? "" : "zero" }, h("i", { class: k }), h("b", {}, taka(v)), " ", t))));
}

// ---- tables ---------------------------------------------------------------------------------------------------
/** columns: { label, cell, sort?, num?, center?, wide? }. `state` keeps the sorting and the page while the data refreshes. */
export function dataTable({ columns, rows, state = {}, href, size = 10, none = ["Nothing here yet"], caption }) {
  const box = h("div", {});
  const draw = () => {
    let list = rows;
    const by = columns[state.sort]?.sort;
    if (by) list = [...rows].sort((a, b) => { const x = by(a), y = by(b); return (x > y ? 1 : x < y ? -1 : 0) * (state.desc ? -1 : 1); });
    const pages = Math.max(1, Math.ceil(list.length / size)), page = Math.min(state.page || 0, pages - 1);
    if (!list.length) return fill(box, empty(...none));
    const sortBy = i => { const first = columns[i].num || columns[i].latest; if (state.sort !== i) Object.assign(state, { sort: i, desc: !!first }); else state.desc = !state.desc; state.page = 0; draw(); box.querySelectorAll("th")[i].querySelector("button").focus(); };
    const go = (to, which) => { state.page = to; draw(); const b = box.querySelector(`[data-go=${which}]`); (b && !b.disabled ? b : box.querySelector(".pager button:not(:disabled)"))?.focus(); };
    // page numbers: the first, the last, and the ones around the open page
    const near = [...Array(pages).keys()].filter(i => pages <= 6 || i === 0 || i === pages - 1 || Math.abs(i - page) <= 1);
    const numbers = near.flatMap((i, at) => [at && i - near[at - 1] > 1 ? h("span", { class: "gap" }, "…") : null,
      h("button", { type: "button", class: "pageno", "aria-label": `Page ${i + 1}`, "aria-current": i === page ? "page" : null, "data-go": "p" + i, onclick: () => go(i, "p" + i) }, i + 1)]);
    const colClass = c => (c.num ? "num " : "") + (c.center ? "mid " : "") + (c.wide ? "wide " : "");
    fill(box, h("div", { class: "scroll" }, h("table", {}, caption ? h("caption", { class: "sr" }, caption) : null,
      h("thead", {}, h("tr", {}, columns.map((c, i) => h("th", { scope: "col", class: colClass(c).trim(), "aria-sort": c.sort && state.sort === i ? (state.desc ? "descending" : "ascending") : null },
        c.sort ? h("button", { type: "button", onclick: () => sortBy(i) }, c.label, icon(state.sort === i ? (state.desc ? "chevron-down" : "chevron-up") : "chevrons-up-down", 13)) : c.label)), href ? h("th", { class: "goto" }, h("span", { class: "sr" }, "Open")) : null)),
      h("tbody", {}, list.slice(page * size, (page + 1) * size).map(r => h("tr", href ? { class: "link", onclick: e => { if (!e.target.closest("a,button") && !String(getSelection())) location.hash = href(r).slice(1); } } : {},
        columns.map((c, i) => h("td", { class: colClass(c).trim(), "data-label": c.label }, href && i === 0 ? h("a", { href: href(r) }, c.cell(r)) : c.cell(r))), href ? h("td", { class: "goto", "aria-hidden": "true" }, icon("chevron-right", 16)) : null))))),
      pages > 1 ? h("nav", { class: "pager", "aria-label": "Pages" }, h("span", { class: "shown" }, `${page * size + 1} to ${Math.min(list.length, (page + 1) * size)} of ${count(list.length)}`),
        btn("Previous", () => go(page - 1, "prev"), { small: true, disabled: page === 0, "data-go": "prev" }), h("span", { class: "pages" }, numbers), btn("Next", () => go(page + 1, "next"), { small: true, disabled: page >= pages - 1, "data-go": "next" })) : null);
  };
  draw();
  return box;
}

/** Search, choices and a date in one row. Calls `changed` with the values; they live in `state`. */
export function filterBar({ state, search, selects = [], date, changed }) {
  const clear = btn("Clear filters", () => { for (const k of Object.keys(state)) if (k !== "sort" && k !== "desc") delete state[k]; row.replaceWith(filterBar({ state, search, selects, date, changed })); changed(); }, { kind: "quiet", small: true });
  const sync = () => { clear.hidden = !["q", "date", ...selects.map(s => s.key)].some(k => state[k]); };
  const set = (key, value) => { state[key] = value; state.page = 0; sync(); changed(); };
  const row = h("div", { class: "filters", role: "search" },
    search ? h("span", { class: "searchbox" }, icon("search", 16), h("input", { type: "search", placeholder: search, "aria-label": search, value: state.q || "", oninput: e => set("q", e.target.value) })) : null,
    selects.map(s => h("select", { "aria-label": s.label, onchange: e => set(s.key, e.target.value) }, h("option", { value: "" }, s.label), s.options.map(([v, t]) => h("option", { value: v, selected: state[s.key] === v }, t)))),
    date ? h("label", { class: "inline" }, date, h("input", { type: "date", value: state.date || "", onchange: e => set("date", e.target.value) })) : null, clear);
  sync();
  return row;
}
export const has = (q, ...texts) => !q || texts.join(" ").toLowerCase().includes(q.trim().toLowerCase());

// ---- dialogs, toasts, menus, tabs ---------------------------------------------------------------------------------
export function dialog(title, { wide } = {}) {
  const body = h("div", { class: "body" }), d = h("dialog", { class: wide ? "wide" : "", "aria-label": title },
    h("header", {}, h("h2", {}, title), h("button", { type: "button", class: "iconbtn", "aria-label": "Close", onclick: () => d.close() }, icon("x"))), body);
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", e => { if (e.target === d) d.close(); });
  document.body.append(d); d.showModal();
  return { body, close: () => d.close() };
}

/** Ask, then do it. The dialog stays open with the reason if the service says no; nothing is reported done before it answers. */
export function confirmAction({ title, text, action, danger, run, done }) {
  const { body, close } = dialog(title), err = h("p", { class: "err", role: "alert" });
  const go = btn(action, async () => {
    go.disabled = true; err.textContent = "";
    try { await run(); close(); if (done) toast(done); } catch (e) { err.textContent = e.message; go.disabled = false; }
  }, { kind: danger ? "danger" : "primary" });
  add(body, h("p", {}, text), err, h("div", { class: "actions" }, btn("Cancel", close), go));
}

export function toast(text, tone = "good") {
  let host = document.querySelector(".toasts");
  if (!host) document.body.append(host = h("div", { class: "toasts", role: "status", "aria-live": "polite" }));
  const t = h("div", { class: "toast " + tone }, icon(tone === "good" ? "circle-check" : "circle-alert"), text);
  host.append(t); setTimeout(() => t.remove(), 4500);
}

/** A button that opens a small panel under it. `fill` returns the content each time it opens. */
export function menu(trigger, fill, { label, wide } = {}) {
  const pop = h("div", { class: "pop" + (wide ? " wide" : ""), hidden: true });
  const shut = () => { pop.hidden = true; trigger.setAttribute("aria-expanded", "false"); };
  trigger.setAttribute("aria-expanded", "false"); if (label) trigger.setAttribute("aria-label", label);
  trigger.addEventListener("click", () => { if (!pop.hidden) return shut(); pop.replaceChildren(); add(pop, fill(shut)); pop.hidden = false; trigger.setAttribute("aria-expanded", "true"); });
  const box = h("div", { class: "menu" }, trigger, pop);
  box.addEventListener("keydown", e => { if (e.key === "Escape" && !pop.hidden) { shut(); trigger.focus(); } });
  box.addEventListener("focusout", e => { if (e.relatedTarget && !box.contains(e.relatedTarget)) shut(); });
  const outside = e => { if (!box.isConnected) return document.removeEventListener("pointerdown", outside); if (!box.contains(e.target)) shut(); };
  setTimeout(() => document.addEventListener("pointerdown", outside));
  return box;
}

/** tabs: [id, label, () => content]. `state.tab` keeps the open one. */
export function tabs(items, state, label) {
  const out = h("div", { role: "tabpanel", id: "tabpanel", tabindex: 0 });
  const open = (id, focus) => {
    state.tab = id;
    for (const b of bar.children) { const on = b.dataset.id === id; b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; if (on && focus) b.focus(); }
    out.setAttribute("aria-labelledby", "tab-" + id); out.replaceChildren(); add(out, items.find(i => i[0] === id)[2]());
  };
  const bar = h("div", { class: "tabs", role: "tablist", "aria-label": label }, items.map(([id, text]) =>
    h("button", { type: "button", role: "tab", id: "tab-" + id, "aria-controls": "tabpanel", "data-id": id, onclick: () => open(id) }, text)));
  bar.addEventListener("keydown", e => {
    const at = items.findIndex(i => i[0] === state.tab), to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: items.length - 1 }[e.key];
    if (to != null) { e.preventDefault(); open(items[(to + items.length) % items.length][0], true); }
  });
  open(items.some(i => i[0] === state.tab) ? state.tab : items[0][0]);
  return h("div", {}, bar, out);
}

export const toggle = (name, label, hint, fallback = true, changed) => h("label", { class: "switch" },
  h("span", {}, h("b", {}, label), h("small", {}, hint)),
  h("input", { type: "checkbox", role: "switch", checked: prefs.get(name, fallback), onchange: e => { prefs.set(name, e.target.checked); changed?.(e.target.checked); toast(e.target.checked ? `${label}: on` : `${label}: off`); } }));
