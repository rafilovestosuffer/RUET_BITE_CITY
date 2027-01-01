// The case list and the overview parts that both portals share.
import { h, fill, api, runQuery, isAdmin, session, taka, count, usd, clock, runName, caseHref, plain, BANKS } from "./core.js";
import { panel, bankTags, dataTable, filterBar, has, caseBadge, kindName, outcomeName, priority, priorityBadge, PRIORITY_RULE, moneyBar, badge } from "./ui.js";
import { heading } from "./shell.js";

const path = () => (isAdmin() ? "/admin/cases" : "/portal/cases") + runQuery();
export const loadCases = () => api(path());
/** Reports that turned out not to be a theft are left out of the money totals. */
export const thefts = cases => cases.filter(c => c.kind === "THEFT" && !["REJECTED", "DUPLICATE"].includes(c.outcome));
export function totals(cases) {
  const t = thefts(cases), sum = k => t.reduce((n, c) => n + (c[k] || 0), 0);
  return { stolen: sum("stolen"), frozen: sum("frozen"), cash: sum("escaped"), open: t.some(c => c.status === "OPEN") };
}
/** The order a reviewer reads a run in: open cases first (urgent, unsure, newest), then closed ones as they were opened. */
export const ordered = cases => {
  const num = c => Number(String(c.case_id).replace(/\D/g, "")) || 0, cmp = (x, y) => (x > y ? 1 : x < y ? -1 : 0);
  return [...cases].sort((a, b) => (b.status === "OPEN") - (a.status === "OPEN") || (a.status === "OPEN"
    ? (b.urgent - a.urgent) || (b.unsure - a.unsure) || cmp(b.opened_at || "", a.opened_at || "")
    : cmp(b.run_key, a.run_key) || cmp(a.opened_at || "", b.opened_at || "") || num(a) - num(b)));
};
export const tally =(cases, name) => { const m = new Map(); for (const c of cases) { const k = name(c); if (k) m.set(k, (m.get(k) || 0) + 1); } return m; };

const caseName = c => h("span", { class: "two" }, h("b", {}, c.case_id), h("small", {}, session.run ? kindName(c.kind) : runName(c.run_key)));
const COLUMNS = {
  name: { label: "Case", cell: caseName, sort: c => c.run_key + c.case_id.padStart(8) },
  priority: { label: "Priority", cell: priorityBadge, latest: true, sort: c => ["", "Low", "Medium", "High"].indexOf(priority(c)) },
  status: { label: "Status", cell: c => h("span", { class: "tags" }, caseBadge(c), c.unsure ? badge("Unsure", "warn") : null, c.temporary ? badge(`Temporary freeze ${taka(c.temporary)}`, "warn") : null), sort: outcomeName },
  about: { label: "What happened", wide: true, cell: c => h("span", { class: "two" }, h("span", {}, c.headline || "No headline yet"), h("small", {}, c.status === "OPEN" ? `Last step: ${plain(c.last_step) || "none yet"}.` : plain(c.top_reason), !/^Linked/.test(c.last_step || "") && (c.linked || []).length ? ` Linked to ${c.linked.join(", ")}.` : "")) },
  banks: { label: "Banks", cell: c => h("div", { class: "banks" }, bankTags(c.banks)), sort: c => c.banks.length },
  money: { label: "Stolen", num: true, cell: c => c.stolen ? h("span", { class: "two" }, h("span", {}, taka(c.stolen)), thefts([c]).length ? moneyBar({ stolen: c.stolen, frozen: c.frozen, cash: c.escaped || 0, open: c.status === "OPEN" }, { compact: true }) : null) : "–", sort: c => c.stolen || 0 },
  risk: { label: "At risk", num: true, cell: c => (c.at_risk ? taka(c.at_risk) : "–"), sort: c => c.at_risk || 0 },
  opened: { label: "Opened", latest: true, cell: c => clock(c.opened_at), sort: c => c.opened_at || "" },
  cost: { label: "LLM cost", num: true, cell: c => usd(c.cost), sort: c => c.cost || 0 },
};
export const caseTable = (rows, keys, options) => dataTable({ rows, href: caseHref, columns: keys.map(k => COLUMNS[k]), caption: "Cases", ...options });

export function casesPage(page, state) {
  let all = null;
  const list = h("div", {}), draw = () => {
    if (!all) return;
    const rows = all.filter(c => has(state.q, c.case_id, c.headline, c.last_step, c.stolen, ...c.banks, ...c.banks.map(b => BANKS[b])) && (!state.priority || priority(c) === state.priority) && (!state.status || outcomeName(c) === state.status)
      && (!state.bank || c.banks.includes(state.bank)) && (!state.kind || c.kind === state.kind) && (!state.date || (c.opened_at || "").startsWith(state.date)));
    fill(list, h("p", { class: "countline", role: "status" }, rows.length === all.length ? `${all.length} cases` : `${rows.length} of ${all.length} cases`),
      panel(null, caseTable(rows, ["name", "priority", "status", "about", "banks", "money", "risk", "opened", "cost"], { state, size: 12, none: all.length ? ["No case matches these filters", "Clear a filter to see more."] : ["No cases yet", "A case appears here as soon as a customer's message needs one."] })));
  };
  const statuses = ["Open", "Recovered", "Partly recovered", "Lost", "Not a theft", "Duplicate", "Freeze lifted", "Release refused", "Unfinished"];
  fill(page.root, heading(isAdmin() ? "All cases" : "Cases", isAdmin() ? "Every case at every bank. Open one to follow the money and each decision." : "Cases that involve your bank. Urgent and unsure ones come first."),
    filterBar({ state, search: "Search case, bank or text", changed: draw, date: "Opened on", selects: [{ key: "priority", label: "Any priority", options: ["High", "Medium", "Low"].map(x => [x, x]) }, { key: "status", label: "Any status", options: statuses.map(x => [x, x]) },
      { key: "kind", label: "Any type", options: [["THEFT", "Theft report"], ["RELEASE", "Release request"]] }, { key: "bank", label: "Any bank", options: Object.entries(BANKS) }] }),
    list, h("details", { class: "explain" }, h("summary", {}, "How priority is worked out"), h("p", {}, PRIORITY_RULE)));
  page.live(list, loadCases, d => { all = d; draw(); });
}

export const statusRows = cases => [...tally(cases, outcomeName)].sort((a, b) => b[1] - a[1]).map(([k, n]) => [k, n, { Recovered: "good", "Freeze lifted": "good", Open: "info", "Partly recovered": "warn", "Release refused": "warn", Lost: "bad", Unfinished: "bad" }[k] || "calm"]);
export const priorityRows = cases => ["High", "Medium", "Low"].map(p => [p, cases.filter(c => priority(c) === p).length, { High: "bad", Medium: "warn", Low: "calm" }[p]]);
export const bankRows = cases => Object.entries(BANKS).map(([k, name]) => [name, cases.filter(c => c.banks.includes(k)).length, "calm"]);
export const moneyPanel = cases => { const t = totals(cases); return h("section", { class: "moneyhead" }, h("div", {}, h("b", {}, taka(t.stolen)), h("span", {}, `reported stolen in ${count(thefts(cases).length)} thefts`)), moneyBar(t)); };
