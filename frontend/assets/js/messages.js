// Every customer message and what became of it: a case, an answer, or a reply without a case. Both portals share this page;
// the server gives a bank only the messages written through it.
import { h, fill, add, api, runQuery, isAdmin, BANKS, count, clock, day, sentence, plain, runName, caseHref, session } from "./core.js";
import { badge, bankTags, listPanel, kpis, dataTable, filterBar, has, dialog } from "./ui.js";
import { heading } from "./shell.js";

const OUTCOME = { CASE: ["Case opened", "info"], ANSWERED: ["Question answered", "good"], NO_CASE: ["Replied, no case", ""], WAITING: ["Being read", "pending"] };
const outcomeBadge = m => badge(...(OUTCOME[m.outcome] || [m.outcome, ""]));
const LANGUAGE = { bn: "Bangla", banglish: "Banglish", en: "English" };
/** What an answer rested on: the bank's own notices, and the documents by their ids. */
const sources = m => (m.sources || []).length ? h("span", { class: "tags" }, m.sources.map(s => badge(s === "notice" ? "The bank's own notices" : s, s === "notice" ? "info" : ""))) : null;

function read(m) {
  const { body, close } = dialog(`Message ${m.message_id}`, { wide: true });
  add(body, h("p", { class: "soft" }, `${m.customer || "Customer"}, ${BANKS[m.bank] || m.bank}, ${clock(m.at)} on ${day(m.at)}${session.run ? "" : `, run ${runName(m.run_key)}`}`),
    h("h3", {}, "What the customer wrote"), h("p", { class: "told" }, m.text),
    h("h3", {}, "What the service understood"), h("p", {}, m.understood || "Not read yet."),
    h("p", { class: "soft" }, [m.intent ? `Read as: ${String(m.intent).replaceAll("_", " ").toLowerCase()}` : "", LANGUAGE[m.language] ? `language: ${LANGUAGE[m.language]}` : "", m.read_by_rules ? "read by keyword rules because no model answered" : "read by AI, checked by code"].filter(Boolean).join(", ") + "."),
    h("h3", {}, "What it did"), h("p", {}, outcomeBadge(m), m.case_id ? [" ", h("a", { href: caseHref(m), onclick: close }, `Open case ${m.case_id}`)] : null),
    m.reply ? h("p", { class: "told" }, sentence(m.reply)) : null,
    (m.why || []).length ? h("ul", { class: "why" }, m.why.map(w => h("li", {}, sentence(w)))) : null,
    sources(m) ? h("p", {}, "Answered from: ", sources(m)) : null);
}

export function messagesPage(page, state) {
  const body = h("div", {}), figures = h("div", {});
  let all = null;
  const draw = () => {
    if (!all) return;
    const rows = all.filter(m => has(state.q, m.message_id, m.customer, m.text, m.understood, m.case_id, m.reply) && (!state.outcome || m.outcome === state.outcome) && (!state.bank || m.bank === state.bank));
    const n = k => all.filter(m => m.outcome === k).length;
    fill(figures, kpis({ label: "Messages", value: count(all.length), hint: isAdmin() ? "at every bank" : "written through your bank", name: "mail" }, { label: "Opened or joined a case", value: count(n("CASE")), hint: "theft reports and release requests", name: "folder" },
      { label: "Questions answered", value: count(n("ANSWERED")), hint: "from notices and documents", name: "circle-check", tone: "good" }, { label: "Replied without a case", value: count(n("NO_CASE")), hint: n("WAITING") ? `${count(n("WAITING"))} being read now` : "nothing is waiting", name: "inbox" }));
    fill(body, h("p", { class: "countline", role: "status" }, `${rows.length === all.length ? all.length : `${rows.length} of ${all.length}`} ${all.length === 1 ? "message" : "messages"}`), dataTable({ state: state.t ||= {}, size: 12, rows, caption: "Messages", none: all.length ? ["No message matches these filters"] : ["No messages yet", session.demo ? "The demo data has no message list. Sign in to see the messages of a run." : "A message appears here as soon as the city delivers it."], columns: [
        { label: "City time", latest: true, cell: m => clock(m.at), sort: m => m.run_key + m.at },
        { label: "Message", cell: m => h("span", { class: "two" }, h("button", { type: "button", class: "linkish", onclick: () => read(m) }, m.message_id), h("small", {}, m.customer || "")), sort: m => m.message_id },
        ...(isAdmin() ? [{ label: "Bank", cell: m => bankTags([m.bank]), sort: m => m.bank }] : []),
        { label: "What the service understood", wide: true, cell: m => h("span", { class: "two" }, h("span", { class: "clamp" }, m.understood || "Not read yet"), h("small", { class: "clamp" }, m.text)) },
        { label: "What became of it", cell: m => h("span", { class: "two decided" }, outcomeBadge(m), m.case_id ? h("a", { href: caseHref(m) }, `Case ${m.case_id}`) : sources(m)), sort: m => m.outcome }] }));
  };
  fill(page.root, heading("Messages", isAdmin() ? "Every message a customer wrote, at every bank, and what the service did with it: a case, an answer, or a reply without a case."
    : "Every message written through your bank and what the service did with it. An answer shows the notices and documents it used."),
    figures, listPanel(filterBar({ state, search: "Search message, customer or text", changed: draw, selects: [{ key: "outcome", label: "Any outcome", options: Object.entries(OUTCOME).map(([k, v]) => [k, v[0]]) },
      ...(isAdmin() ? [{ key: "bank", label: "Any bank", options: Object.entries(BANKS) }] : [])] }), body),
    h("p", { class: "foot" }, "A message is never left without an answer and never waits for a click. Choose a message id to read it in full."));
  // the recorded demo data may be older than this page: it then shows an empty list instead of an error
  page.live(body, () => api((isAdmin() ? "/admin/messages" : "/portal/messages") + runQuery()).catch(e => { if (session.demo && e.status === 404) return []; throw e; }), d => { all = d; draw(); }, 6000);
}
