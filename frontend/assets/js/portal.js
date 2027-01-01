// The bank portal. The server takes the bank from the signed-in officer and sends other banks' details already reduced.
import { h, fill, api, runQuery, session, prefs, BANKS, count, taka, clock, ago, day, sentence, plain, caseHref } from "./core.js";
import { icon } from "./icons.js";
import { btn, badge, panel, padded, strip, field, dataTable, filterBar, has, dialog, confirmAction, toast, freezeBadge, freezeKind, tabs, empty } from "./ui.js";
import { heading } from "./shell.js";
import { hourChart, rankBars } from "./charts.js";
import { loadCases, caseTable, moneyPanel, statusRows, priorityRows } from "./cases.js";
import { settingsPage } from "./admin.js";

export function overview(page) {
  const body = h("div", { class: "stack" });
  fill(page.root, heading("Overview", `Cases and freezes that involve ${BANKS[session.user.bank_id]}.`, h("a", { class: "btn primary", href: "#/portal/cases" }, "Open all cases")), body);
  page.live(body, async () => { const [cases, freezes, notices] = await Promise.all([loadCases(), api("/portal/freezes" + runQuery()), api("/portal/notices")]); return { cases, freezes, notices }; }, ({ cases, freezes, notices }) => {
    const open = cases.filter(c => c.status === "OPEN"), held = freezes.filter(f => ["ACTIVE", "STARTING", "UNDER_REVIEW"].includes(f.status)), first = open.filter(c => c.urgent || c.unsure);
    fill(body, moneyPanel(cases),
      strip([[count(cases.length), "cases", "#/portal/cases"], [count(open.length), "open"], [count(priorityRows(cases)[0][1]), "high priority"], [count(held.length), "freezes at your bank", "#/portal/freezes"], [taka(held.reduce((t, f) => t + f.amount, 0)), "held at your bank", "#/portal/freezes"], [count(held.filter(f => f.kind === "TEMPORARY").length), "temporary freezes", "#/portal/freezes"]]),
      panel("Look at these first", caseTable(first, ["name", "priority", "status", "about", "banks", "risk"], { size: 5, none: ["Nothing urgent", "No open case at your bank is urgent or unsure."] })),
      h("div", { class: "trio" }, panel("Cases opened per hour", hourChart(cases)), panel("Where cases stand", rankBars(statusRows(cases))), panel("Open cases by priority", rankBars(priorityRows(cases), count, "No open cases."))),
      h("div", { class: "duo" }, panel("Recently closed", caseTable(cases.filter(c => c.status !== "OPEN").slice(0, 5), ["name", "status", "about"], { none: ["No closed cases yet"] })),
        panel("Your bank's notices", notices.length ? h("ul", { class: "plainlist pad" }, notices.slice(0, 3).map(n => h("li", {}, h("b", {}, n.title), h("p", {}, n.body), h("small", {}, ago(n.updated))))) : empty("No notices yet", "Write one and the service uses it in its next answer.", h("a", { class: "btn", href: "#/portal/notices" }, "Write a notice")))));
  });
}

export function freezes(page, state) {
  const body = h("div", {});
  let data = null;
  const draw = () => {
    if (!data) return;
    const rows = data.filter(f => has(state.q, f.freeze_id, f.case_id, f.account_id, f.basis) && (!state.kind || f.kind === state.kind)), of = (...s) => rows.filter(f => s.includes(f.status));
    const list = (key, rows, none) => () => dataTable({ state: state[key] ||= {}, size: 12, rows, href: caseHref, none, columns: [{ label: "Account", cell: f => h("b", {}, f.account_id), sort: f => f.account_id }, { label: "Case", cell: f => f.case_id, sort: f => f.case_id }, { label: "Freeze", cell: f => f.freeze_id, sort: f => f.freeze_id },
      { label: "Amount", num: true, cell: f => taka(f.amount), sort: f => f.amount }, { label: "Kind", cell: f => freezeKind(f.kind), sort: f => f.kind }, { label: "Status", cell: f => freezeBadge(f.status), sort: f => f.status }, { label: "Rule", cell: f => f.basis || "–", sort: f => f.basis || "" }, { label: "Since", latest: true, cell: f => clock(f.updated), sort: f => f.updated || "" }] });
    const force = of("ACTIVE"), starting = of("STARTING", "UNDER_REVIEW"), past = rows.filter(f => !["ACTIVE", "STARTING", "UNDER_REVIEW"].includes(f.status));
    fill(body, tabs([["force", `In force (${force.length})`, list("t1", force, ["No freeze is in force"])], ["starting", `Starting or under review (${starting.length})`, list("t2", starting, ["Nothing is starting or under review"])], ["past", `Lifted or ended (${past.length})`, list("t3", past, ["No freeze has been lifted"])]], state, "Freezes"));
  };
  fill(page.root, heading("Freezes at your bank", "Every freeze your bank accepted from the service. A freeze covers an amount, never a whole account."),
    filterBar({ state, search: "Search account, case or rule", changed: draw, selects: [{ key: "kind", label: "Any kind", options: [["PERMANENT", "Permanent"], ["TEMPORARY", "Temporary"]] }] }), h("section", { class: "panel tabbed" }, body),
    h("p", { class: "foot" }, "Requests your bank has not answered yet, and approvals, are shown inside each case. Your bank answers them in its own system."));
  page.live(body, () => api("/portal/freezes" + runQuery()), d => { data = d; draw(); }, 5000);
}

export function notices(page) {
  const list = h("div", {});
  const edit = n => {
    const { body, close } = dialog(n ? "Replace this notice" : "Write a notice"), err = h("p", { class: "err", role: "alert" });
    const title = h("input", { required: true, maxlength: 120, value: n?.title, placeholder: "Thursday closing time" }), text = h("textarea", { rows: 4, required: true, maxlength: 1500, value: n?.body, placeholder: "On Thursday our branches close at 2 PM." }), save = h("button", { class: "btn primary" }, n ? "Replace notice" : "Add notice");
    body.append(h("form", { class: "formstack", onsubmit: async e => { e.preventDefault(); save.disabled = true; err.textContent = "";
      try { await api("/portal/notices" + (n ? "/" + n.id : ""), { method: n ? "PUT" : "POST", body: { title: title.value, body: text.value } }); close(); toast(n ? "Notice replaced" : "Notice added"); live.now(); } catch (x) { err.textContent = x.message; save.disabled = false; } } },
      field("Title", title), field("Text", text, "Customers may read this word for word."), err, h("div", { class: "actions" }, btn("Cancel", close), save)));
    title.focus();
  };
  fill(page.root, heading("Notices", "Short messages your bank writes itself. The service uses them in its very next answer.", btn("Write a notice", () => edit(), { kind: "primary" })),
    h("p", { class: "note" }, icon("info", 16), "Notices only help to answer questions. They can never allow a freeze: only the bank's documents can."), list);
  const live = page.live(list, () => api("/portal/notices"), items => fill(list, items.length ? panel(null, h("ul", { class: "plainlist notices" }, items.map(n => h("li", { class: "line" }, h("div", {}, h("b", {}, n.title), h("p", {}, n.body), h("small", {}, `Updated ${ago(n.updated)}${n.created_by ? ` by ${n.created_by}` : ""}`)),
    h("span", { class: "row" }, btn("Replace", () => edit(n), { small: true }), btn("Remove", () => confirmAction({ title: "Remove this notice?", text: `“${n.title}” will no longer be used in answers.`, action: "Remove notice", danger: true, run: async () => { await api("/portal/notices/" + n.id, { method: "DELETE" }); live.now(); }, done: "Notice removed" }), { small: true, kind: "danger" })))))) : panel(null, empty("No notices yet", "Tell customers about opening hours, maintenance or a new help line."))), 0);
}

export function documents(page, state) {
  const body = h("div", {}), read = () => prefs.get("docs_read", []);
  let docs = null;
  const open = d => {
    const { body: b } = dialog(d.title, { wide: true });
    b.append(h("p", { class: "soft" }, `${d.doc_id}, in force from ${day(d.effective)}${d.replaces ? `, replaces ${d.replaces}` : ""}`), h("h3", {}, "What the service understood"), h("p", {}, d.summary || "–"), h("h3", {}, "Full text"), h("p", { class: "told" }, d.text));
    if (!read().includes(d.doc_id)) { prefs.set("docs_read", [...read(), d.doc_id]); draw(); }
  };
  const draw = () => {
    if (!docs) return;
    const seen = read(), rows = docs.filter(d => has(state.q, d.doc_id, d.title, d.summary) && (!state.issuer || (state.issuer === "CITY") === (d.issuer === "CITY")) && (!state.force || String(d.in_force) === state.force) && (!state.unread || !seen.includes(d.doc_id)) && (!state.use || d.used_for.some(u => !u.startsWith("answering"))));
    fill(body, h("p", { class: "countline", role: "status" }, `${rows.length} of ${docs.length} documents, ${docs.filter(d => !seen.includes(d.doc_id)).length} unread in this browser`), panel(null, dataTable({ state, size: 12, rows, none: ["No document matches these filters"], columns: [
      { label: "Document", wide: true, cell: d => h("span", { class: "two" }, h("button", { type: "button", class: "linkish" + (seen.includes(d.doc_id) ? "" : " unread"), onclick: () => open(d) }, d.title), h("small", {}, `${d.doc_id}${seen.includes(d.doc_id) ? "" : ", unread"}`)), sort: d => d.title },
      { label: "Issued by", cell: d => (d.issuer === "CITY" ? "City Banking Office" : BANKS[d.issuer] || d.issuer), sort: d => d.issuer }, { label: "Type", cell: d => sentence((d.doc_type || "").toLowerCase()) || "–", sort: d => d.doc_type || "" }, { label: "In force from", latest: true, cell: d => day(d.effective), sort: d => d.effective || "" },
      { label: "Status", cell: d => badge(d.in_force ? "In force" : "Not in force", d.in_force ? "good" : ""), sort: d => String(d.in_force) }, { label: "Used for", cell: d => h("span", { class: "tags" }, d.used_for.map(u => badge(sentence(u.replace(/^answering.*/, "answers only")), u.startsWith("answering") ? "" : "info"))) }] })));
  };
  fill(page.root, heading("Policies and documents", "Your bank's manuals, circulars and notices, and the city's, as the service reads them."), h("p", { class: "note" }, icon("info", 16), "Read only. Only fraud documents can allow a freeze; the others are used to answer customers' questions."),
    filterBar({ state, search: "Search title or text", changed: () => draw(), selects: [{ key: "issuer", label: "Any issuer", options: [["BANK", "Your bank"], ["CITY", "City Banking Office"]] }, { key: "force", label: "In force or not", options: [["true", "In force"], ["false", "Not in force"]] }, { key: "use", label: "Any use", options: [["rules", "Used for freezes and releases"]] }, { key: "unread", label: "Read and unread", options: [["1", "Unread"]] }] }), body);
  page.live(body, () => api("/portal/documents"), d => { docs = d; draw(); }, 0);
}

export function corrections(page, state) {
  const body = h("div", {});
  fill(page.root, heading("Corrections", "Decisions your officers marked as wrong. The next similar case at your bank uses them."), body, h("p", { class: "foot" }, "To add one, open a case and choose “Mark this decision wrong” on the step."));
  page.live(body, () => api("/portal/corrections"), c => fill(body, panel(null, dataTable({ state, size: 12, rows: c.items, href: caseHref, none: ["No corrections yet", "Open a case to mark a decision wrong."], columns: [{ label: "Case", cell: x => h("b", {}, x.case_id), sort: x => x.case_id }, { label: "What was wrong", cell: x => badge(sentence(x.reason_code.replaceAll("_", " ").toLowerCase()), "warn"), sort: x => x.reason_code },
    { label: "Why", wide: true, cell: x => x.note }, { label: "Applies to", wide: true, cell: x => plain(x.pattern.replaceAll("|", ", ")).replaceAll("_", " ").toLowerCase() }, { label: "Officer", cell: x => x.officer, sort: x => x.officer }, { label: "When", latest: true, cell: x => ago(x.at), sort: x => x.at }] }))), 8000);
}

export const settings = page => settingsPage(page, [["Name", session.user.name || "–"], ["Email", session.user.email], ["Role", "Fraud officer"], ["Bank", `${BANKS[session.user.bank_id]} (${session.user.bank_id})`]],
  [["urgent", "Urgent cases", "While money in a case is not safely frozen."], ["temporary", "Temporary freezes", "They end by themselves unless they are confirmed."], ["unsure", "Unsure decisions", "When the service says what it is not certain about."]]);
