// The admin portal: the whole service, every bank.
import { h, fill, add, api, runQuery, prefs, session, BANKS, count, taka, usd, clock, ago, plain, sentence, runName, caseHref } from "./core.js";
import { icon } from "./icons.js";
import { btn, badge, bankTags, panel, padded, strip, field, facts, dataTable, filterBar, has, dialog, confirmAction, toast, empty, tabs, toggle, outcomeName } from "./ui.js";
import { heading, signOut } from "./shell.js";
import { hourChart, rankBars } from "./charts.js";
import { loadCases, caseTable, moneyPanel, statusRows, priorityRows, bankRows, tally, reviewPanels } from "./cases.js";

const portalBadge = s => badge(s === "ACTIVE" ? "Portal open" : "Portal suspended", s === "ACTIVE" ? "good" : "bad");
const officerBadge = s => badge({ APPROVED: "Approved", PENDING: "Waiting for approval", SUSPENDED: "Suspended" }[s] || s, { APPROVED: "good", PENDING: "warn", SUSPENDED: "bad" }[s]);

function changeBank(b, after) {
  const stop = b.status === "ACTIVE";
  confirmAction({ title: stop ? `Suspend ${b.name}'s portal?` : `Reopen ${b.name}'s portal?`, action: stop ? "Suspend portal" : "Reopen portal", danger: stop,
    text: stop ? "Its officers can no longer open the portal. The service keeps handling every case of this bank." : "Its approved officers can open the portal again.",
    run: async () => { await api(`/admin/banks/${b.bank_id}/${stop ? "suspend" : "activate"}`, { method: "POST" }); after(); }, done: stop ? `${b.name}'s portal is suspended` : `${b.name}'s portal is open` });
}
function changeOfficer(u, approve, after) {
  const no = u.status === "PENDING" ? "Decline" : "Suspend";
  confirmAction({ title: approve ? `Approve ${u.name}?` : `${no} ${u.name}?`, action: approve ? "Approve officer" : `${no} officer`, danger: !approve,
    text: approve ? `They will see every case that involves ${BANKS[u.bank_id]}.` : no === "Decline" ? "They cannot open the portal. The request is kept as suspended, and you can approve it later." : `They can no longer open ${BANKS[u.bank_id]}'s portal.`,
    run: async () => { await api(`/admin/users/${u.id}/${approve ? "approve" : "suspend"}`, { method: "POST" }); after(); }, done: approve ? `${u.name} is approved` : no === "Decline" ? `${u.name}'s request is declined` : `${u.name} is suspended` });
}
const officerActions = (u, after) => h("span", { class: "row" }, u.status !== "APPROVED" ? btn("Approve", () => changeOfficer(u, true, after), { small: true, kind: "primary" }) : null, u.status !== "SUSPENDED" ? btn(u.status === "PENDING" ? "Decline" : "Suspend", () => changeOfficer(u, false, after), { small: true, kind: "danger" }) : null);

// ---- overview --------------------------------------------------------------------------------------------------
export function overview(page) {
  const body = h("div", { class: "stack" });
  fill(page.root, heading("Overview", "What the service is doing across all banks.", h("a", { class: "btn", href: "#/admin/banks" }, "Review officers"), h("a", { class: "btn primary", href: "#/admin/cases" }, "Open all cases")), body);
  const live = page.live(body, async () => { const [o, cases, a, users] = await Promise.all([api("/admin/overview" + runQuery()), loadCases(), api("/admin/activity" + runQuery()), api("/admin/users")]); return { o, cases, a, users }; }, ({ o, cases, a, users }) => {
    const waiting = users.filter(u => u.status === "PENDING"), closed = cases.filter(c => c.status !== "OPEN"), open = cases.filter(c => c.status === "OPEN"), high = priorityRows(cases)[0][1];
    const needs = [...waiting.map(u => h("li", {}, icon("users"), h("span", {}, h("b", {}, u.name), ` asks for access at ${BANKS[u.bank_id]}`), officerActions(u, live.now))),
      ...o.banks.filter(b => b.status !== "ACTIVE").map(b => h("li", {}, icon("lock"), h("span", {}, h("b", {}, b.name), "'s portal is suspended"), btn("Reopen portal", () => changeBank(b, live.now), { small: true }))),
      o.events.errors ? h("li", {}, icon("circle-alert"), h("span", {}, h("b", {}, count(o.events.errors)), " city events failed"), h("a", { class: "btn small", href: "#/admin/activity" }, "See failures")) : null,
      !o.city.key_set && !session.demo ? h("li", {}, icon("plug"), h("span", {}, h("b", {}, "The city key is missing."), " The service cannot receive events."), h("a", { class: "btn small", href: "#/admin/settings" }, "Set the key")) : null].filter(Boolean);
    fill(body, moneyPanel(cases),
      strip([[count(o.totals.cases), "cases", "#/admin/cases"], [count(open.length), "open"], [count(high), "high priority"], [`${o.banks.filter(b => b.status === "ACTIVE").length} of ${o.banks.length}`, "bank portals open", "#/admin/banks"], [count(waiting.length), "officers waiting", "#/admin/banks"],
        [count(o.events.c), `city events, ${count(o.events.waiting)} in progress`, "#/admin/activity"], [usd(o.llm.cost), `LLM cost, ${count(o.llm.calls)} calls`, "#/admin/cost"]]),
      needs.length ? panel("Needs the admin", h("ul", { class: "needs" }, needs)) : null,
      reviewPanels(cases),
      resiliencePanel(o.resilience),
      h("div", { class: "trio" }, panel("Cases opened per hour", hourChart(cases)), panel("Where cases stand", rankBars(statusRows(cases))), panel("Cases by bank", rankBars(bankRows(cases)), h("p", { class: "foot" }, "A case that crosses banks counts at each of them."))),
      h("div", { class: "duo" }, panel("Latest activity", stepList(a.steps.slice(0, 7))), panel("Open cases by priority", rankBars(priorityRows(cases), count, "No open cases."), closed.length ? h("p", { class: "foot" }, `${closed.length} of ${cases.length} cases are closed.`) : null)));
  });
}
/** What failed and was absorbed: a bank that did not answer, a repeated or missed event, a restart, a model outage. */
function resiliencePanel(r) {
  if (!r) return null;
  const seen = r.groups.filter(g => g.count), wait = r.freeze_wait || {};
  return panel("When things went wrong",
    strip([[count(r.total), "failures on record", "#/admin/activity"], ...seen.slice(0, 5).map(g => [count(g.count), g.label.toLowerCase(), "#/admin/activity"]),
      wait.median_minutes != null ? [`${wait.median_minutes} min`, `from message to first freeze request (median of ${count(wait.cases)} cases, city minutes)`] : null]),
    h("p", { class: "foot" }, r.started_at ? `The backend last started ${ago(r.started_at)} (start number ${count(r.starts)}). ` : "",
      "Every failure is kept with what the service did about it: open Activity and failures, then Failures."));
}
const stepList = steps => steps.length ? h("ul", { class: "steps" }, steps.map(s => h("li", {}, h("time", {}, clock(s.at_city)), h("span", {}, plain(s.step), s.case_id ? h("a", { href: caseHref(s) }, `Case ${s.case_id}`) : null), bankTags(s.banks)))) : empty("No activity yet");

// ---- banks and officers --------------------------------------------------------------------------------------------
export function banks(page, state) {
  const body = h("div", {}), s = state;
  let data = null;
  const draw = () => {
    if (!data) return;
    const { o, users, cases } = data, officers = users.filter(u => u.role === "officer"), last = id => cases.filter(c => c.banks.includes(id)).map(c => c.closed_at || c.opened_at).sort().at(-1);
    const bankRows = o.banks.filter(b => has(s.q, b.name, b.bank_id) && (!s.status || b.status === s.status)), people = officers.filter(u => has(s.q, u.name, u.email, BANKS[u.bank_id], u.bank_id) && (!s.officer || u.status === s.officer));
    fill(body, h("div", { class: "stack" },
      panel(`Officers (${people.length})`, dataTable({ state: s.t2 ||= {}, size: 8, rows: people, none: ["No officers match", "New requests appear here when an officer signs up."], columns: [
        { label: "Officer", cell: u => h("span", { class: "two" }, h("b", {}, u.name), h("small", {}, u.email)), sort: u => u.name.toLowerCase() }, { label: "Bank", cell: u => BANKS[u.bank_id], sort: u => u.bank_id },
        { label: "Status", cell: u => officerBadge(u.status), sort: u => ["PENDING", "SUSPENDED", "APPROVED"].indexOf(u.status) }, { label: "Registered", latest: true, cell: u => ago(u.created), sort: u => u.created }, { label: "Actions", cell: u => officerActions(u, live.now) }] })),
      panel("Banks", dataTable({ state: s.t1 ||= {}, rows: bankRows, none: ["No bank matches"], columns: [
        { label: "Bank", cell: b => h("span", { class: "two" }, h("b", {}, b.name), h("small", {}, b.bank_id)), sort: b => b.name }, { label: "Portal", cell: b => portalBadge(b.status), sort: b => b.status },
        { label: "Officers", num: true, cell: b => count(Object.values(b.officers).reduce((x, y) => x + y, 0)), sort: b => Object.values(b.officers).reduce((x, y) => x + y, 0) }, { label: "Cases", num: true, cell: b => count(b.cases), sort: b => b.cases },
        { label: "Open", num: true, cell: b => count(b.open), sort: b => b.open }, { label: "Failures", num: true, cell: b => count(b.failures), sort: b => b.failures }, { label: "Last case activity", latest: true, cell: b => clock(last(b.bank_id)) || "–", sort: b => last(b.bank_id) || "" },
        { label: "Actions", cell: b => h("span", { class: "row" }, btn("Details", () => bankDetail(b, officers, cases), { small: true, "aria-label": `Details of ${b.name}` }), btn(b.status === "ACTIVE" ? "Suspend" : "Reopen", () => changeBank(b, live.now), { small: true, kind: b.status === "ACTIVE" ? "danger" : "primary" })) }] }),
        h("p", { class: "foot" }, "Suspending a bank closes its portal only. The service keeps handling every case of that bank."))));
  };
  fill(page.root, heading("Banks and officers", "Decide who may open a bank's portal."),
    filterBar({ state: s, search: "Search bank, name or email", changed: draw, selects: [{ key: "officer", label: "Any officer status", options: [["PENDING", "Waiting for approval"], ["APPROVED", "Approved"], ["SUSPENDED", "Suspended"]] }, { key: "status", label: "Any portal status", options: [["ACTIVE", "Portal open"], ["SUSPENDED", "Portal suspended"]] }] }), body);
  const live = page.live(body, async () => { const [o, users, cases] = await Promise.all([api("/admin/overview" + runQuery()), api("/admin/users"), loadCases()]); return { o, users, cases }; }, d => { data = d; draw(); }, 6000);
}
function bankDetail(b, officers, cases) {
  const { body, close } = dialog(b.name, { wide: true }), mine = cases.filter(c => c.banks.includes(b.bank_id)), people = officers.filter(u => u.bank_id === b.bank_id);
  add(body, facts([["Code", b.bank_id], ["Portal", portalBadge(b.status)], ["Cases", `${b.cases}, ${b.open} open`], ["Failures", count(b.failures)]]),
    h("h3", {}, "Officers"), people.length ? h("ul", { class: "plainlist" }, people.map(u => h("li", { class: "line" }, h("span", { class: "two" }, h("b", {}, u.name), h("small", {}, u.email)), officerBadge(u.status)))) : h("p", { class: "soft" }, "No officer has signed up yet."),
    h("h3", {}, "Cases"), h("div", { onclick: e => { if (e.target.closest("tbody tr")) close(); } }, caseTable(mine, ["name", "status", "about", "money"], { size: 5, none: ["No case involves this bank yet"] })));
}

// ---- activity ---------------------------------------------------------------------------------------------------------
export function activity(page, state) {
  const body = h("div", {});
  let data = null;
  const draw = () => {
    if (!data) return;
    const q = x => has(state.q, x.case_id, x.step, x.what, x.result, x.detail);
    const steps = data.steps.filter(x => q(x) && (!state.bank || x.banks.includes(state.bank)) && (!state.who || (state.who === "system") === (x.actor === "system")) && (!state.date || (x.at_city || "").startsWith(state.date)));
    const fails = data.failures.filter(x => q(x) && (!state.bank || x.bank === state.bank));
    fill(body, tabs([["steps", `Activity (${steps.length})`, () => dataTable({ state: state.t1 ||= {}, size: 15, rows: steps, none: ["No activity matches"], columns: [
      { label: "City time", latest: true, cell: x => clock(x.at_city), sort: x => x.at_city || "" }, { label: "Case", cell: x => x.case_id ? h("a", { href: caseHref(x) }, x.case_id) : x.message_id || "–", sort: x => x.case_id || "" }, { label: "Who", cell: x => x.actor === "system" ? "The service" : BANKS[x.actor] || "Bank", sort: x => x.actor },
      { label: "What was done", wide: true, cell: x => plain(x.step) }, { label: "Result", wide: true, cell: x => sentence(x.result).slice(0, 120) || "–" }, { label: "Banks", cell: x => bankTags(x.banks) }] })],
    ["failures", `Failures (${fails.length})`, () => dataTable({ state: state.t2 ||= {}, size: 15, rows: fails, none: ["Nothing has failed"], columns: [
      { label: "When", latest: true, cell: x => ago(x.at), sort: x => x.at }, { label: "Case", cell: x => x.case_id ? h("a", { href: caseHref(x) }, x.case_id) : "–", sort: x => x.case_id || "" }, { label: "Bank", cell: x => BANKS[x.bank] || "–", sort: x => x.bank || "" }, { label: "What failed", cell: x => sentence(x.what) }, { label: "Detail", wide: true, cell: x => sentence(x.detail) },
      { label: "What the service did", wide: true, cell: x => x.handled ? sentence(x.handled) : "–" }] })]], state, "Activity"));
  };
  fill(page.root, heading("Activity and failures", "The latest 150 steps across all banks, and everything that went wrong."),
    filterBar({ state, search: "Search case or step", changed: draw, date: "City date", selects: [{ key: "bank", label: "Any bank", options: Object.entries(BANKS) }, { key: "who", label: "Done by anyone", options: [["system", "The service"], ["bank", "A bank"]] }] }), h("section", { class: "panel tabbed" }, body));
  page.live(body, () => api("/admin/activity" + runQuery()), d => { data = d; draw(); });
}

// ---- cost ------------------------------------------------------------------------------------------------------------------
export function cost(page, state) {
  const body = h("div", { class: "stack" });
  fill(page.root, heading("LLM cost", "AI only reads messages, scans and documents. Tracing, rules and decisions are plain code and cost nothing."), session.demo ? h("p", { class: "note" }, icon("info", 16), "These costs are demo figures, not measured spending.") : null, body);
  page.live(body, () => api("/admin/costs" + runQuery()), c => {
    const sum = k => c.by_case.reduce((t, r) => t + (r[k] || 0), 0), models = new Map();
    for (const r of c.by_purpose) models.set(r.model, (models.get(r.model) || 0) + r.cost);
    const runs = new Map(); for (const r of c.by_case) runs.set(r.run_key || "", (runs.get(r.run_key || "") || 0) + r.cost);
    fill(body, strip([[usd(c.total.cost), "total, estimated"], [usd(c.per_case_average), "average per case"], [count(c.total.calls), "calls"], [count(sum("tokens_in")), "tokens read"], [count(sum("tokens_out")), "tokens written"]]),
      h("div", { class: "duo" }, panel("Cost by model", rankBars([...models].sort((a, b) => b[1] - a[1]).map(([m, v]) => [m.split("/").at(-1), v, "calm"]), usd)), panel("Cost by run", rankBars([...runs].map(([k, v]) => [k ? runName(k) : "Document library", v, "calm"]), usd))),
      panel("By case or message", dataTable({ state: state.t1 ||= { sort: 5, desc: true }, rows: c.by_case, none: ["No AI calls yet"], columns: [
        { label: "Case or message", cell: r => r.run_key && /^C/.test(r.what) ? h("a", { href: caseHref({ run_key: r.run_key, case_id: r.what }) }, r.what) : r.what, sort: r => r.what }, { label: "Run", cell: r => (r.run_key ? runName(r.run_key) : "Document library"), sort: r => r.run_key || "" },
        { label: "Calls", num: true, cell: r => count(r.calls), sort: r => r.calls }, { label: "Tokens read", num: true, cell: r => count(r.tokens_in), sort: r => r.tokens_in || 0 }, { label: "Tokens written", num: true, cell: r => count(r.tokens_out), sort: r => r.tokens_out || 0 }, { label: "Cost", num: true, cell: r => usd(r.cost), sort: r => r.cost }] })),
      panel("By purpose and model", dataTable({ state: state.t2 ||= {}, rows: c.by_purpose, none: ["No AI calls yet"], columns: [
        { label: "Purpose", cell: r => sentence(String(r.purpose).replaceAll("_", " ")), sort: r => r.purpose }, { label: "Model", cell: r => r.model, sort: r => r.model }, { label: "Calls", num: true, cell: r => count(r.calls), sort: r => r.calls }, { label: "Failed", num: true, cell: r => count(r.failed), sort: r => r.failed || 0 },
        { label: "Average time", num: true, cell: r => `${(r.avg_ms / 1000).toFixed(1)} s`, sort: r => r.avg_ms }, { label: "Cost", num: true, cell: r => usd(r.cost), sort: r => r.cost }] })));
  }, 8000);
}

// ---- city connection ----------------------------------------------------------------------------------------------------------
export function city(page) {
  const body = h("div", {});
  fill(page.root, heading("City connection", "Switch between the Test Runner and the Evaluator without a new deployment."), body);
  const live = page.live(body, () => api("/admin/city"), c => {
    const url = h("input", { value: c.url, required: true, type: "url" }), key = h("input", { type: "password", autocomplete: "off", placeholder: c.key_set ? `Set (${c.key_hint}). Type a new key to replace it.` : "Paste the city key" }), err = h("p", { class: "err", role: "alert" }), out = h("div", { role: "status" });
    const save = h("button", { class: "btn primary" }, "Save connection");
    const readyOut = h("div", { role: "status" });
    const drillBank = h("select", { "aria-label": "Bank for the outage drill" }, Object.entries(BANKS).map(([k, v]) => h("option", { value: k }, v)));
    const check = btn("Check connection", async () => { check.disabled = true; fill(out, "Checking…"); try { const r = await api("/admin/city/check", { method: "POST" }); fill(out, r.ok ? badge(`Connected: ${r.documents} bank documents readable`, "good", "check") : badge(`Not connected: ${[r.error, r.message].filter(Boolean).join(", ")}`, "bad")); } catch (e) { fill(out, badge(e.message, "bad")); } check.disabled = false; });
    fill(body, h("div", { class: "stack narrow" }, panel("Connection", h("form", { class: "pad formstack", onsubmit: async e => { e.preventDefault(); err.textContent = ""; save.disabled = true; try { await api("/admin/city", { method: "POST", body: { url: url.value, key: key.value } }); key.value = ""; toast("Connection saved"); } catch (x) { err.textContent = x.message; } save.disabled = false; } },
      field("City address (CITY_URL)", url), field("City key (CITY_KEY)", key, "Leave empty to keep the key that is set."), err, h("div", { class: "row" }, save, check), out)),
    panel("Ready for a run?", padded(h("p", {}, "Checks everything a run needs in one go: database, city, rule cards, the model and what is left on its key."),
      h("div", { class: "row" }, btn("Run the checks", async () => { fill(readyOut, "Checking…"); try { const r = await api("/admin/ready"); fill(readyOut, h("ul", { class: "plainlist" }, r.checks.map(c => h("li", { class: "line" }, h("span", {}, h("b", {}, c.what), " ", c.detail), badge(c.ok ? "OK" : "Needs attention", c.ok ? "good" : "bad"))))); } catch (e) { fill(readyOut, badge(e.message, "bad")); } })), readyOut)),
    panel("Outage drill", c.drills_allowed === false ? padded(h("p", {}, "Drills are switched off for this city connection, because it is not a Test Runner on this machine. A drill holds back real requests for a short while, so on the Evaluator it has to be allowed on purpose."),
      h("div", { class: "row" }, btn("Allow drills on this connection", () => confirmAction({ title: "Allow drills on this city connection?", text: "Use this only when you want to show an outage live. Switching to another city forbids them again.", action: "Allow drills", danger: true,
        run: async () => { await api("/admin/drill/allow", { method: "POST", body: { on: true } }); live.now(); }, done: "Drills are allowed on this connection" }), { kind: "danger" })))
    : padded(h("p", {}, "For 30 seconds every request to one bank fails before it leaves, as if the bank were down. The requests are kept, sent again under the same key and delivered once. Watch it under Activity and failures. The drill ends by itself."),
      c.local === false ? h("div", { class: "row" }, btn("Forbid drills on this connection again", async () => { await api("/admin/drill/allow", { method: "POST", body: { on: false } }); live.now(); }, { small: true })) : null,
      h("div", { class: "row" }, drillBank, btn("Start a 30 second outage", () => confirmAction({ title: `Make ${BANKS[drillBank.value]} unreachable for 30 seconds?`, text: "Only requests from this service to that bank are held back. Cases of other banks keep going.", action: "Start the drill", danger: true,
        run: async () => { await api("/admin/drill/outage", { method: "POST", body: { bank: drillBank.value, seconds: 30 } }); }, done: `${BANKS[drillBank.value]} is unreachable for 30 seconds` }), { kind: "danger" })),
      h("p", {}, "Or switch the model off for 60 seconds: messages are then read by keyword rules and closing texts come from fixed templates, and each step says so."),
      h("div", { class: "row" }, btn("Switch the model off for 60 seconds", () => confirmAction({ title: "Switch the model off for 60 seconds?", text: "No model is called meanwhile. Cases keep going on the keyword reader.", action: "Start the drill", danger: true,
        run: async () => { await api("/admin/drill/model", { method: "POST", body: { seconds: 60 } }); }, done: "The model is off for 60 seconds" }), { kind: "danger" })))),
    panel("Restart the backend", padded(h("p", {}, "Stops the process; the host starts it again. It then resumes unfinished work and fetches every event it missed. No action is sent twice."),
      btn("Restart backend", () => confirmAction({ title: "Restart the backend now?", text: "The panels are unavailable for a few seconds. Events sent meanwhile are fetched on start.", action: "Restart backend", danger: true, run: async () => { await api("/admin/restart", { method: "POST" }); setTimeout(() => location.reload(), 6000); }, done: "Restarting. This page reloads in a few seconds." }), { kind: "danger", name: "refresh-cw" })))));
  }, 0);
}

// ---- settings --------------------------------------------------------------------------------------------------------------------
/** Shared by both portals. Notification choices are kept in this browser: the service has no place for them yet. */
export function settingsPage(page, rows, switches) {
  fill(page.root, heading("Settings", "Your account and what this browser notifies you about."), h("div", { class: "stack narrow" }, panel("Profile", padded(facts(rows))),
    panel("Notifications", h("div", { class: "pad" }, switches.map(([k, label, hint]) => toggle("notify_" + k, label, hint)), h("p", { class: "soft" }, "Kept in this browser only."))),
    panel("Security", padded(h("p", {}, "A sign-in ends after 12 hours. The server checks your role and bank on every request."), h("p", { class: "soft" }, "Passwords cannot be changed here yet."), btn(session.demo ? "Leave the demo" : "Sign out", signOut, { name: "log-out" })))));
}
export const account = page => settingsPage(page, [["Name", session.user.name || "–"], ["Email", session.user.email], ["Role", "Service admin"]],
  [["officers", "Officers waiting for approval", "When someone signs up for a bank's portal."], ["banks", "Suspended bank portals", "While a bank's portal is closed."], ["failures", "Failures", "When a bank, the city or a model does not answer."]]);
