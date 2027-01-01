// The bank portal. The server takes the bank from the signed-in officer and sends other banks' details already reduced.
import { h, fill, api, runQuery, session, prefs, BANKS, count, taka, clock, ago, day, sentence, plain, caseHref } from "./core.js";
import { icon } from "./icons.js";
import { btn, badge, panel, padded, listPanel, kpis, more, field, dataTable, filterBar, has, dialog, confirmAction, toast, freezeBadge, freezeKind, tabs, empty } from "./ui.js";
import { heading } from "./shell.js";
import { hourChart, rankBars, perHour, spark } from "./charts.js";
import { loadCases, caseTable, moneyPanel, statusRing, priorityRows, reviewPanels } from "./cases.js";
import { settingsPage } from "./admin.js";

export function overview(page) {
  const body = h("div", { class: "stack" });
  fill(page.root, heading("Overview", `Cases and freezes that involve ${BANKS[session.user.bank_id]}.`, h("a", { class: "btn", href: "#/portal/notices" }, icon("megaphone", 16), "Write a notice"), h("a", { class: "btn primary", href: "#/portal/cases" }, icon("folder", 16), "Open all cases")), body);
  page.live(body, async () => { const [cases, freezes, notices] = await Promise.all([loadCases(), api("/portal/freezes" + runQuery()), api("/portal/notices")]); return { cases, freezes, notices }; }, ({ cases, freezes, notices }) => {
    const open = cases.filter(c => c.status === "OPEN"), held = freezes.filter(f => ["ACTIVE", "STARTING", "UNDER_REVIEW"].includes(f.status));
    const temporary = held.filter(f => f.kind === "TEMPORARY").length, high = priorityRows(cases)[0][1], newest = Math.max(0, ...notices.map(n => n.updated));
    fill(body, moneyPanel(cases),
      kpis({ label: "Cases", value: count(cases.length), hint: `${count(open.length)} open now`, name: "folder", href: "#/portal/cases", chart: spark(perHour(cases.map(c => c.opened_at)), "Cases opened per city hour") },
        { label: "High priority", value: count(high), hint: high ? "money at your bank is not frozen yet" : "no urgent case at your bank", name: "triangle-alert", tone: high ? "bad" : "", href: "#/portal/cases?priority=High" },
        { label: "Active freezes", value: count(held.length), hint: `${taka(held.reduce((t, f) => t + f.amount, 0))} held, ${count(temporary)} temporary`, name: "snowflake", href: "#/portal/freezes", chart: spark(perHour(freezes.map(f => f.updated)), "Freezes updated per city hour") },
        { label: "Your notices", value: count(notices.length), hint: newest ? `last changed ${ago(newest)}` : "none written yet", name: "megaphone", href: "#/portal/notices" }),
      reviewPanels(cases, { mine: c => c.urgent || c.unsure, risk: true }),
      h("div", { class: "trio" }, panel(["Case overview", "chart-pie"], statusRing(cases)), panel(["Cases opened per hour", "chart-column"], hourChart(cases)), panel(["Open cases by priority", "gauge"], rankBars(priorityRows(cases), count, "No open cases."))),
      h("div", { class: "duo" }, panel(["Recently closed", "circle-check", more("All cases", "#/portal/cases")], caseTable(cases.filter(c => c.status !== "OPEN").sort((a, b) => ((b.closed_at || "") > (a.closed_at || "") ? 1 : -1)).slice(0, 5), ["name", "status", "about"], { none: ["No closed cases yet"] })),
        panel(["Your bank's notices", "megaphone", notices.length ? more("All notices", "#/portal/notices") : null], notices.length ? h("ul", { class: "plainlist pad" }, notices.slice(0, 3).map(n => h("li", {}, h("b", {}, n.title), h("p", {}, n.body), h("small", {}, ago(n.updated))))) : empty("No notices yet", "Write one and the service uses it in its next answer.", h("a", { class: "btn", href: "#/portal/notices" }, "Write a notice")))));
  });
}

export function freezes(page, state) {
  const body = h("div", {}), figures = h("div", {});
  let data = null;
  const draw = () => {
    if (!data) return;
    const rows = data.filter(f => has(state.q, f.freeze_id, f.case_id, f.account_id, f.basis) && (!state.kind || f.kind === state.kind)), of = (...s) => rows.filter(f => s.includes(f.status));
    const list = (key, rows, none) => () => dataTable({ state: state[key] ||= {}, size: 12, rows, href: caseHref, none, columns: [{ label: "Account", cell: f => h("b", {}, f.account_id), sort: f => f.account_id }, { label: "Case", cell: f => f.case_id, sort: f => f.case_id }, { label: "Freeze", cell: f => f.freeze_id, sort: f => f.freeze_id },
      { label: "Amount", num: true, cell: f => taka(f.amount), sort: f => f.amount }, { label: "Kind", cell: f => freezeKind(f.kind), sort: f => f.kind }, { label: "Status", cell: f => freezeBadge(f.status), sort: f => f.status }, { label: "Rule", cell: f => f.basis || "–", sort: f => f.basis || "" }, { label: "Since", latest: true, cell: f => clock(f.updated), sort: f => f.updated || "" }] });
    const force = of("ACTIVE"), starting = of("STARTING", "UNDER_REVIEW"), past = rows.filter(f => !["ACTIVE", "STARTING", "UNDER_REVIEW"].includes(f.status));
    const all = (...s) => data.filter(f => s.includes(f.status)), sum = l => taka(l.reduce((t, f) => t + f.amount, 0)), now = all("ACTIVE"), soon = all("STARTING", "UNDER_REVIEW"), short = [...now, ...soon].filter(f => f.kind === "TEMPORARY"), over = data.length - now.length - soon.length;
    fill(figures, kpis({ label: "In force", value: count(now.length), hint: `${sum(now)} held`, name: "snowflake", tone: now.length ? "good" : "" }, { label: "Starting or under review", value: count(soon.length), hint: soon.length ? sum(soon) : "nothing is waiting", name: "hourglass" },
      { label: "Temporary", value: count(short.length), hint: short.length ? "end by themselves unless confirmed" : "every freeze is permanent or ended", name: "clock", tone: short.length ? "warn" : "" }, { label: "Lifted or ended", value: count(over), hint: "no longer hold any money", name: "circle-x" }));
    fill(body, tabs([["force", `In force (${force.length})`, list("t1", force, ["No freeze is in force"])], ["starting", `Starting or under review (${starting.length})`, list("t2", starting, ["Nothing is starting or under review"])], ["past", `Lifted or ended (${past.length})`, list("t3", past, ["No freeze has been lifted"])]], state, "Freezes"));
  };
  fill(page.root, heading("Freezes at your bank", "Every freeze your bank accepted from the service. A freeze covers an amount, never a whole account."), figures,
    listPanel(filterBar({ state, search: "Search account, case or rule", changed: draw, selects: [{ key: "kind", label: "Any kind", options: [["PERMANENT", "Permanent"], ["TEMPORARY", "Temporary"]] }] }), body, true),
    h("p", { class: "foot" }, "Requests your bank has not answered yet, and approvals, are shown inside each case. Your bank answers them in its own system."));
  page.live(body, () => api("/portal/freezes" + runQuery()), d => { data = d; draw(); }, 5000);
}

export function notices(page, state) {
  const list = h("div", {});
  let all = null;
  const edit = n => {
    const { body, close } = dialog(n ? "Replace this notice" : "Write a notice"), err = h("p", { class: "err", role: "alert" });
    const title = h("input", { required: true, maxlength: 120, value: n?.title, placeholder: "Thursday closing time" }), text = h("textarea", { rows: 4, required: true, maxlength: 1500, value: n?.body, placeholder: "On Thursday our branches close at 2 PM." }), save = h("button", { class: "btn primary" }, n ? "Replace notice" : "Add notice");
    body.append(h("form", { class: "formstack", onsubmit: async e => { e.preventDefault(); save.disabled = true; err.textContent = "";
      try { await api("/portal/notices" + (n ? "/" + n.id : ""), { method: n ? "PUT" : "POST", body: { title: title.value, body: text.value } }); close(); toast(n ? "Notice replaced" : "Notice added"); live.now(); } catch (x) { err.textContent = x.message; save.disabled = false; } } },
      field("Title", title), field("Text", text, "Customers may read this word for word."), err, h("div", { class: "actions" }, btn("Cancel", close), save)));
    title.focus();
  };
  fill(page.root, heading("Notices", "Short messages your bank writes itself. The service uses them in its very next answer.", btn("Write a notice", () => edit(), { kind: "primary", name: "plus" })),
    h("p", { class: "note" }, icon("info", 16), "Notices only help to answer questions. They can never allow a freeze: only the bank's documents can."), listPanel(filterBar({ state, search: "Search title, text or author", changed: () => draw() }), list));
  const card = n => h("article", { class: "notice" }, h("header", {}, h("h3", {}, n.title), badge("In use", "good")), h("p", {}, n.body),
    h("dl", {}, h("div", {}, h("dt", {}, "Used in answers to"), h("dd", {}, `${BANKS[session.user.bank_id]} customers`)), h("div", {}, h("dt", {}, "Last changed"), h("dd", {}, ago(n.updated))), n.created_by ? h("div", {}, h("dt", {}, "Written by"), h("dd", {}, n.created_by)) : null),
    h("footer", {}, btn("Replace", () => edit(n), { small: true, name: "pencil" }), btn("Remove", () => confirmAction({ title: "Remove this notice?", text: `“${n.title}” will no longer be used in answers.`, action: "Remove notice", danger: true, run: async () => { await api("/portal/notices/" + n.id, { method: "DELETE" }); live.now(); }, done: "Notice removed" }), { small: true, kind: "danger", name: "trash-2" })));
  const draw = () => {
    if (!all) return;
    const rows = all.filter(n => has(state.q, n.title, n.body, n.created_by));
    fill(list, h("p", { class: "countline", role: "status" }, rows.length === all.length ? `${all.length} ${all.length === 1 ? "notice" : "notices"}` : `${rows.length} of ${all.length} notices`),
      rows.length ? h("div", { class: "cards" }, rows.map(card)) : all.length ? empty("No notice matches", "Clear the search to see them all.") : empty("No notices yet", "Tell customers about opening hours, maintenance or a new help line.", btn("Write a notice", () => edit(), { kind: "primary", name: "plus" })));
  };
  const live = page.live(list, () => api("/portal/notices"), d => { all = d; draw(); }, 0);
}

export function documents(page, state) {
  const body = h("div", {}), figures = h("div", {}), read = () => prefs.get("docs_read", []);
  let docs = null;
  const save = d => { const a = h("a", { href: URL.createObjectURL(new Blob([`${d.title}\n${d.doc_id}\n\n${d.text}`], { type: "text/plain" })), download: d.doc_id + ".txt" }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
  const open = d => {
    const { body: b } = dialog(d.title, { wide: true });
    b.append(h("p", { class: "soft" }, `${d.doc_id}, in force from ${day(d.effective)}${d.replaces ? `, replaces ${d.replaces}` : ""}`), h("h3", {}, "What the service understood"), h("p", {}, d.summary || "–"), h("div", { class: "line" }, h("h3", {}, "Full text"), btn("Download text", () => save(d), { small: true, name: "download" })), h("p", { class: "told paper" }, d.text));
    if (!read().includes(d.doc_id)) { prefs.set("docs_read", [...read(), d.doc_id]); draw(); }
  };
  const draw = () => {
    if (!docs) return;
    const seen = read(), rows = docs.filter(d => has(state.q, d.doc_id, d.title, d.summary) && (!state.issuer || (state.issuer === "CITY") === (d.issuer === "CITY")) && (!state.force || String(d.in_force) === state.force) && (!state.unread || !seen.includes(d.doc_id)) && (!state.use || d.used_for.some(u => !u.startsWith("answering"))));
    const force = docs.filter(d => d.in_force).length, rules = docs.filter(d => d.in_force && d.used_for.some(u => !u.startsWith("answering"))).length;
    fill(figures, kpis({ label: "Documents", value: count(docs.length), hint: "your bank's and the city's", name: "file-text" }, { label: "In force today", value: count(force), hint: `${count(docs.length - force)} replaced or not valid yet`, name: "circle-check", tone: "good" }, { label: "Freeze and release rules", value: count(rules), hint: "the others only answer questions", name: "scale" },
      { label: "Unread", value: count(docs.filter(d => !seen.includes(d.doc_id)).length), hint: "in this browser", name: "eye" }));
    fill(body, h("p", { class: "countline", role: "status" }, rows.length === docs.length ? `${docs.length} documents` : `${rows.length} of ${docs.length} documents`), dataTable({ state, size: 12, rows, none: ["No document matches these filters"], columns: [
      { label: "Document", wide: true, cell: d => h("span", { class: "two" }, h("button", { type: "button", class: "linkish" + (seen.includes(d.doc_id) ? "" : " unread"), onclick: () => open(d) }, d.title), h("small", {}, `${d.doc_id}${seen.includes(d.doc_id) ? "" : ", unread"}`)), sort: d => d.title },
      { label: "Issued by", cell: d => (d.issuer === "CITY" ? "City Banking Office" : BANKS[d.issuer] || d.issuer), sort: d => d.issuer }, { label: "Type", cell: d => sentence((d.doc_type || "").toLowerCase()) || "–", sort: d => d.doc_type || "" }, { label: "In force from", latest: true, cell: d => day(d.effective), sort: d => d.effective || "" },
      { label: "Status", cell: d => badge(d.in_force ? "In force" : "Not in force", d.in_force ? "good" : ""), sort: d => String(d.in_force) }, { label: "Used for", cell: d => h("span", { class: "tags" }, d.used_for.map(u => badge(sentence(u.replace(/^answering.*/, "answers only")), u.startsWith("answering") ? "" : "info"))) }, { label: "Actions", cell: d => btn("Read", () => open(d), { small: true, name: "eye", "aria-label": `Read ${d.title}` }) }] }));
  };
  fill(page.root, heading("Policies and documents", "Your bank's manuals, circulars and notices, and the city's, as the service reads them."), h("p", { class: "note" }, icon("info", 16), "Read only. Only fraud documents can allow a freeze; the others are used to answer customers' questions."), figures,
    listPanel(filterBar({ state, search: "Search title or text", changed: () => draw(), selects: [{ key: "issuer", label: "Any issuer", options: [["BANK", "Your bank"], ["CITY", "City Banking Office"]] }, { key: "force", label: "In force or not", options: [["true", "In force"], ["false", "Not in force"]] }, { key: "use", label: "Any use", options: [["rules", "Used for freezes and releases"]] }, { key: "unread", label: "Read and unread", options: [["1", "Unread"]] }] }), body));
  page.live(body, () => api("/portal/documents"), d => { docs = d; draw(); }, 0);
}

export function corrections(page, state) {
  const body = h("div", {}), figures = h("div", {}), reasonName = code => sentence(code.replaceAll("_", " ").toLowerCase());
  let data = null;
  const draw = () => {
    if (!data) return;
    const all = data.items, rows = all.filter(x => has(state.q, x.case_id, x.note, x.officer, x.pattern) && (!state.reason || x.reason_code === state.reason)), often = [...all.reduce((m, x) => m.set(x.reason_code, (m.get(x.reason_code) || 0) + 1), new Map())].sort((a, b) => b[1] - a[1])[0];
    fill(figures, kpis({ label: "Corrections", value: count(all.length), hint: "used in the next similar case", name: "message-square-warning" }, { label: "Cases corrected", value: count(new Set(all.map(x => x.run_key + x.case_id)).size), hint: "at your bank", name: "folder" },
      { label: "Most common reason", value: often ? reasonName(often[0]) : "–", hint: often ? `${count(often[1])} of ${count(all.length)}` : "nothing recorded yet", name: "chart-column", tone: "text" }, { label: "Latest", value: all.length ? ago(Math.max(...all.map(x => x.at))) : "–", hint: all.length ? `by ${all.reduce((a, b) => (b.at > a.at ? b : a)).officer}` : "nothing recorded yet", name: "clock", tone: "text" }));
    fill(body, h("p", { class: "countline", role: "status" }, rows.length === all.length ? `${all.length} ${all.length === 1 ? "correction" : "corrections"}` : `${rows.length} of ${all.length} corrections`),
      dataTable({ state, size: 12, rows, href: caseHref, none: all.length ? ["No correction matches these filters"] : ["No corrections yet", "Open a case and choose “Mark this decision wrong” on the step you disagree with.", h("a", { class: "btn", href: "#/portal/cases" }, "Open the cases")], columns: [{ label: "Case", cell: x => h("b", {}, x.case_id), sort: x => x.case_id }, { label: "What was wrong", cell: x => badge(reasonName(x.reason_code), "warn"), sort: x => x.reason_code },
        { label: "Why", wide: true, cell: x => x.note }, { label: "Applies to", wide: true, cell: x => plain(x.pattern.replaceAll("|", ", ")).replaceAll("_", " ").toLowerCase() }, { label: "Officer", cell: x => x.officer, sort: x => x.officer }, { label: "When", latest: true, cell: x => ago(x.at), sort: x => x.at }] }));
  };
  const bar = codes => filterBar({ state, search: "Search case, note or officer", changed: draw, selects: [{ key: "reason", label: "Any reason", options: codes.map(c => [c, reasonName(c)]) }] });
  const tools = h("div", {}, bar([]));
  fill(page.root, heading("Corrections", "Decisions your officers marked as wrong. The next similar case at your bank uses them."), figures, listPanel(tools, body),
    h("p", { class: "foot" }, "To add one, open a case and choose “Mark this decision wrong” on the step. A correction never undoes what was already done."));
  page.live(body, () => api("/portal/corrections"), d => { if (!data) fill(tools, bar(d.reason_codes)); data = d; draw(); }, 8000);
}

export const settings = page => settingsPage(page, [["Name", session.user.name || "–"], ["Email", session.user.email], ["Role", "Fraud officer"], ["Bank", `${BANKS[session.user.bank_id]} (${session.user.bank_id})`]],
  [["urgent", "Urgent cases", "While money in a case is not safely frozen."], ["temporary", "Temporary freezes", "They end by themselves unless they are confirmed."], ["unsure", "Unsure decisions", "When the service says what it is not certain about."]]);
