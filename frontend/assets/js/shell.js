// The frame around every signed-in page: sidebar, search, run picker, notifications, profile.
import { h, fill, add, api, session, prefs, isAdmin, BANKS, clock, ago, caseHref, plain, taka, runName, wallTime } from "./core.js";
import { icon } from "./icons.js";
import { btn, badge, menu, caseBadge, has } from "./ui.js";

export const ADMIN_LINKS = [["#/admin", "Overview", "house"], ["#/admin/banks", "Banks and officers", "building-2"], ["#/admin/cases", "All cases", "folder"], ["#/admin/messages", "Messages", "inbox"], ["#/admin/activity", "Activity and failures", "activity"],
  ["#/admin/cost", "LLM cost", "coins"], ["#/admin/settings", "City connection", "plug"], ["#/admin/account", "Settings", "settings"]];
export const PORTAL_LINKS = [["#/portal", "Overview", "house"], ["#/portal/cases", "Cases", "folder"], ["#/portal/messages", "Messages", "inbox"], ["#/portal/freezes", "Freezes", "snowflake"], ["#/portal/notices", "Notices", "megaphone"],
  ["#/portal/documents", "Policies and documents", "file-text"], ["#/portal/corrections", "Corrections", "message-square-warning"], ["#/portal/settings", "Settings", "settings"]];

/** What needs a look, worked out from the same data the pages show. Kinds can be switched off in Settings. */
async function alerts() {
  const out = [], on = k => prefs.get("notify_" + k, true);
  if (isAdmin()) {
    const [users, act, o] = await Promise.all([api("/admin/users"), api("/admin/activity"), api("/admin/overview")]);
    if (on("officers")) users.filter(u => u.status === "PENDING").forEach(u => out.push({ id: "u" + u.id, text: `${u.name} asks for access at ${BANKS[u.bank_id]}`, when: ago(u.created), href: "#/admin/banks" }));
    if (on("banks")) o.banks.filter(b => b.status !== "ACTIVE").forEach(b => out.push({ id: "b" + b.bank_id, text: `${b.name}'s portal is suspended`, when: "", href: "#/admin/banks" }));
    if (on("failures")) act.failures.slice(0, 8).forEach(f => out.push({ id: "f" + f.id, text: `${plain(f.what).replace(/^./, x => x.toUpperCase())}${f.case_id ? ` in case ${f.case_id}` : ""}`, when: ago(f.at), href: "#/admin/activity" }));
  } else {
    for (const c of (await api("/portal/cases")).filter(c => c.status === "OPEN")) {
      const key = c.run_key + c.case_id;
      if (c.urgent && on("urgent")) out.push({ id: "u" + key, text: `Case ${c.case_id} is urgent${c.at_risk ? `: ${taka(c.at_risk)} at your bank is not frozen yet` : ""}`, when: clock(c.opened_at), href: caseHref(c) });
      if (c.temporary && on("temporary")) out.push({ id: "t" + key, text: `Case ${c.case_id}: ${taka(c.temporary)} is held only by a temporary freeze`, when: clock(c.temporary_since), href: caseHref(c) });
      if (c.unsure && on("unsure")) out.push({ id: "s" + key, text: `Case ${c.case_id}: the service is unsure about something`, when: clock(c.opened_at), href: caseHref(c) });
    }
  }
  return out;
}

function bell(page) {
  const dot = h("span", { class: "count", hidden: true }), b = h("button", { type: "button", class: "iconbtn" }, icon("bell", 20), dot);
  let items = [];
  const refresh = async () => {
    items = await alerts().catch(() => items);
    const fresh = items.filter(i => !prefs.get("seen", []).includes(i.id)).length;
    dot.hidden = !fresh; dot.textContent = fresh; b.setAttribute("aria-label", fresh ? `Notifications, ${fresh} new` : "Notifications");
  };
  refresh(); page.timers.push(setInterval(() => { if (!document.hidden) refresh(); }, 15000));
  return menu(b, shut => {
    const seen = prefs.get("seen", []);
    return [h("header", {}, h("h2", {}, "Notifications"), items.length ? btn("Mark all as read", () => { prefs.set("seen", items.map(i => i.id)); refresh(); shut(); }, { kind: "quiet", small: true }) : null),
      items.length ? h("ul", { class: "alerts" }, items.map(i => h("li", { class: seen.includes(i.id) ? "" : "new" }, h("a", { href: i.href, onclick: () => { prefs.set("seen", [...new Set([...seen, i.id])]); refresh(); shut(); } }, i.text, h("small", {}, i.when))))) : h("p", { class: "pad soft" }, "Nothing needs your attention.")];
  }, { wide: true });
}

function search() {
  let cases = null;
  const input = h("input", { type: "search", placeholder: "Find a case, amount or bank", "aria-label": "Find a case", autocomplete: "off" }), out = h("div", { class: "pop results", hidden: true });
  const draw = () => {
    const q = input.value.trim(); out.hidden = !q; if (!q || !cases) return;
    const hit = cases.filter(c => has(q, c.case_id, c.headline, c.stolen, c.stolen?.toLocaleString("en-US"), ...c.banks, ...c.banks.map(b => BANKS[b]))).slice(0, 7);
    fill(out, hit.length ? h("ul", {}, hit.map(c => h("li", {}, h("a", { href: caseHref(c), onclick: () => { out.hidden = true; input.value = ""; } }, h("span", {}, h("b", {}, c.case_id), " ", caseBadge(c)), h("small", {}, c.headline || ""))))) : h("p", { class: "pad soft" }, `No case matches “${q}”.`));
  };
  const load = async () => { cases = await api(isAdmin() ? "/admin/cases" : "/portal/cases").catch(() => []); draw(); };
  input.addEventListener("focus", load); input.addEventListener("input", draw);
  const box = h("div", { class: "find", onkeydown: e => { if (e.key === "Escape") out.hidden = true; if (e.key === "Enter" && e.target === input) { const a = out.querySelector("a"); if (a && !out.hidden) a.click(); } },
    onfocusout: e => { if (!box.contains(e.relatedTarget)) setTimeout(() => { out.hidden = true; }, 120); } }, icon("search"), input, out);
  return box;
}

/** The mark: a bank front, drawn once here and reused on the sign-in page. */
const draw = (markup, cls, box) => { const t = document.createElement("template"); t.innerHTML = `<svg class="${cls}" viewBox="${box}" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${markup}</svg>`; return t.content.firstChild; };
export const logo = () => draw('<path d="M5 15 20 5l15 10v3H5z"/><path d="M9 18v13M16.5 18v13M23.5 18v13M31 18v13M6 31h28M4 35h32"/><circle cx="20" cy="12.5" r="1.6"/>', "logo", "0 0 40 40");
/** Byte City's rooftops, for the foot of the menu. */
export const skyline = () => draw('<path d="M0 59h10V44h12v15M22 50h14V36h16v23M52 46h10V30l7-6 7 6v29M76 52h14V40h12v19M102 48h10V22h4V10l5-8 5 8v12h4v37M130 44h14v15M144 50h10V34h16v25M170 46h12V38h12v21M194 52h14v7h12"/><path d="M118 16h6M42 42v4M42 51v4M69 36v4M69 46v4M121 28v5M121 40v5M162 40v4M162 49v4M188 44v4"/>', "skyline", "0 0 220 60");

export function signOut() { session.clear(); location.hash = "#/login"; }

/** Draw the frame and return the element the page fills. */
export function shell(page, app, active, reroute, switchDemo) {
  const links = isAdmin() ? ADMIN_LINKS : PORTAL_LINKS, who = isAdmin() ? "Admin portal" : BANKS[session.user.bank_id] || "Bank portal";
  const home = links[0][0], show = key => { session.setRun(key); if (location.hash === home) reroute(); else location.hash = home; };
  const runs = h("select", { "aria-label": "Run", onchange: e => { session.setRun(e.target.value); reroute(); } }, h("option", { value: "" }, "All runs")), live = h("span", { class: "live" }), news = h("div", { class: "runnews", role: "status", hidden: true });
  // A run is named by what tells it apart for a person: live or not, when this service first heard of it, and its cases.
  const label = r => [r.run_id, r.status === "RUNNING" ? "live" : r.first_seen ? `started ${wallTime(r.first_seen)}` : (r.status || "").toLowerCase(),
    r.status === "RUNNING" && Number.isFinite(Number(r.minutes_left)) ? `${Math.max(0, Math.round(r.minutes_left))} min left` : r.cases != null ? `${r.cases} ${r.cases === 1 ? "case" : "cases"}` : "", r.current === false ? "other connection" : ""].filter(Boolean).join(", ");
  const loadRuns = async () => {
    const list = await api("/runs").catch(() => null);
    if (!list || !page.alive) return;
    if (session.run && !list.some(r => r.run_key === session.run)) list.push({ run_key: session.run, run_id: session.run.split(":")[1] || session.run, status: "" });
    if (document.activeElement !== runs) fill(runs, ...list.map(r => h("option", { value: r.run_key, selected: r.run_key === session.run }, label(r))), h("option", { value: "", selected: !session.run }, "All runs"));
    const on = list.filter(r => r.status === "RUNNING");
    fill(live, ...on.slice(0, 2).map(r => h("button", { type: "button", title: r.run_key === session.run ? "This run is shown" : "Show this run", "aria-pressed": r.run_key === session.run, onclick: () => show(r.run_key) }, h("i"), h("b", {}, `${r.run_id} live`),
      r.city_now ? h("span", { class: "long" }, ` City time ${clock(r.city_now)},`) : null, Number.isFinite(Number(r.minutes_left)) ? ` ${Math.max(0, Math.round(r.minutes_left))} min left` : "")));
    // a reviewer reading an ended run is told when a new one starts, and decides whether to switch
    const fresh = session.run && !on.some(r => r.run_key === session.run) ? on.find(r => r.current !== false) : null;
    news.hidden = !fresh;
    if (fresh) fill(news, h("span", {}, h("b", {}, `${fresh.run_id} has started.`), ` You are looking at ${runName(session.run)}.`), btn(`Show ${fresh.run_id}`, () => show(fresh.run_key), { small: true, kind: "primary" }));
  };
  loadRuns(); page.timers.push(setInterval(() => { if (!document.hidden) loadRuns(); }, 8000));
  const content = h("main", { id: "main", tabindex: -1 });
  const side = h("nav", { class: "side", id: "side", "aria-label": "Main" }, h("a", { class: "brand", href: links[0][0], title: `Golden Hour, ${who}` }, logo(), h("b", {}, "Golden Hour"), h("span", {}, who)),
    h("ul", {}, links.map(([href, text, name]) => h("li", {}, h("a", { href, title: text, "aria-current": href === active ? "page" : null }, icon(name, 19), h("span", {}, text))))),
    h("div", { class: "side-foot" }, h("p", {}, "The service acts by itself. No case waits for a click."), skyline()));
  // wide screens: the button narrows the menu to its icons and remembers that; small screens: it opens the menu over the page
  const small = () => matchMedia("(max-width: 860px)").matches;
  const open = h("button", { type: "button", class: "iconbtn burger", "aria-label": "Menu", "aria-controls": "side", "aria-expanded": String(!small() && !prefs.get("slim", false)), onclick: () => {
    if (small()) open.setAttribute("aria-expanded", frame.classList.toggle("nav"));
    else { const slim = frame.classList.toggle("slim"); prefs.set("slim", slim); open.setAttribute("aria-expanded", !slim); }
  } }, icon("menu", 20));
  const here = links.find(l => l[0] === active), inside = location.hash.split("?")[0].split("/").slice(4).map(x => { try { return decodeURIComponent(x); } catch { return x; } })[0];
  const trail = h("nav", { class: "trail", "aria-label": "Where you are" }, h("a", { href: home }, isAdmin() ? "Admin portal" : "Officer portal"),
    here ? [icon("chevron-right", 14), inside ? h("a", { href: here[0] }, here[1]) : h("b", { "aria-current": "page" }, here[1])] : null, inside ? [icon("chevron-right", 14), h("b", { "aria-current": "page" }, `Case ${inside}`)] : null);
  const initials = (session.user.name || session.user.email).split(/\s+/).map(w => w[0]).slice(0, 2).join("").toUpperCase();
  const profile = menu(h("button", { type: "button", class: "me" }, h("span", { class: "avatar" }, initials), h("span", { class: "me-text" }, h("b", {}, session.user.name || session.user.email), h("span", {}, isAdmin() ? "Service admin" : "Fraud officer")), icon("chevron-down", 16)), shut => [h("div", { class: "pad who" }, h("b", {}, session.user.name || "Signed in"), h("span", {}, session.user.email), h("span", {}, isAdmin() ? "Service admin" : `Fraud officer, ${who}`)),
    h("a", { class: "item", href: isAdmin() ? "#/admin/account" : "#/portal/settings", onclick: shut }, icon("settings", 16), "Settings"), h("button", { type: "button", class: "item", onclick: signOut }, icon("log-out", 16), session.demo ? "Leave the demo" : "Sign out")], { label: "Your profile" });
  const frame = h("div", { class: "shell" + (prefs.get("slim", false) ? " slim" : "") + (prefs.get("dense", false) ? " dense" : "") }, h("a", { class: "skip", href: "#main", onclick: e => { e.preventDefault(); content.focus(); } }, "Skip to content"), side, h("div", { class: "scrim", onclick: () => open.click() }),
    h("div", { class: "main" }, h("header", { class: "topbar" }, open, trail, search(), live, h("label", { class: "inline" }, h("span", {}, "Run"), runs), bell(page), profile), news,
      session.demo ? h("div", { class: "demo" }, h("span", {}, h("b", {}, "Demo data."), " Every person, account and amount here is fictional. Changes stay in this tab."), h("label", { class: "inline" }, "View as", h("select", { onchange: e => switchDemo(e.target.value) },
        [["admin", "Admin"], ...Object.entries(BANKS).map(([k, v]) => [k, `${v} officer`])].map(([v, t]) => h("option", { value: v, selected: v === (session.user.bank_id || "admin") }, t))))) : null, content));
  fill(app, frame);
  return content;
}

/** The same page, a change of look only: applied at once, without drawing the frame again. */
export const look = (name, on) => document.querySelector(".shell")?.classList.toggle(name, on);

export const heading = (title, text, ...actions) => {
  const kicker = isAdmin() ? "Byte City · Admin Portal" : `Byte City · ${BANKS[session.user.bank_id] || "Bank Portal"}`;
  return h("div", { class: "heading" }, h("div", {}, h("span", { class: "eyebrow" }, kicker), h("h1", {}, title), text ? h("p", {}, text) : null), actions.length ? h("div", { class: "row" }, actions) : null);
};
