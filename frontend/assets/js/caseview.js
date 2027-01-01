// One case, for both portals: where the money is, what the service did and why, and what each bank answered.
import { h, fill, api, session, isAdmin, BANKS, taka, usd, clock, day, ago, plain, sentence, runName, caseHref } from "./core.js";
import { icon } from "./icons.js";
import { btn, badge, bankTags, panel, padded, empty, facts, field, moneyBar, caseBadge, kindName, freezeBadge, freezeKind, dataTable, dialog, tabs, toast } from "./ui.js";
import { moneyMap, nodeState } from "./moneymap.js";

// ---- reading the record ------------------------------------------------------------------------------------
/** Where a step's content comes from: a bank record or answer is verified; text read by AI is only a claim. */
const SOURCES = {
  record: ["Bank record", "good", "Looked up in the bank's own records."],
  answer: ["Bank answer", "good", "The bank itself answered this."],
  claim: ["Read by AI", "warn", "AI read a message or file. It is a claim until the bank records agree."],
  rule: ["Decided by rule", "", "Fixed code decided this from the evidence and the bank's rules. AI does not decide."],
  other: ["Other bank", "", "This step belongs to another bank."],
};
export function sourceOf(s) {
  if (s.reduced) return "other";
  if (s.actor !== "system") return "answer";
  if (/^(Caller's answer|Read the file|Joined a second message)/.test(s.step) || s.detail?.read) return "claim";
  if (/^(Looked up|Matched|Found more|Traced|The file .* matches)/.test(s.step)) return "record";
  return "rule";
}

/** Requests without an answer are kept apart from freezes: the service stores a freeze only after the bank accepts it. */
function requests(steps) {
  const open = new Map(), log = [];
  for (const s of steps) {
    const t = s.step || "";
    let m;
    if ((m = t.match(/^Asked (\w+) to approve a freeze of ([\d,]+) Tk on (\S+)/))) { const r = { bank: m[1], amount: m[2], account: m[3], basis: s.basis, at: s.at, state: "APPROVAL", type: "Approval" }; open.set("a" + m[3], r); log.push(r); }
    else if ((m = t.match(/^Approval for [\d,]+ Tk on (\S+)/))) { const r = open.get("a" + m[1]); if (r) Object.assign(r, { state: s.result === "approved" ? "APPROVED" : "REFUSED", answered: s.at }); }
    else if ((m = t.match(/^Asked (\w+) to freeze ([\d,]+) Tk on (\S+)/))) { const r = { bank: m[1], amount: m[2], account: m[3], basis: s.basis, at: s.at, state: "REQUESTED", type: "Freeze" }; open.set("f" + m[3], r); log.push(r); }
    else if ((m = t.match(/^\w+ (accepted|rejected) the freeze on (\S+)/))) { const r = open.get("f" + m[2]); if (r) Object.assign(r, { state: m[1] === "accepted" ? "ACCEPTED" : "REJECTED", answered: s.at, why: m[1] === "rejected" ? s.result : "" }); }
  }
  return log;
}

function readCase(d) {
  const asked = requests(d.steps), pending = {};
  for (const r of asked) if (r.state === "REQUESTED" || r.state === "APPROVAL") pending[r.account] = r.state;
  for (const f of d.freezes) if (f.status === "STARTING") pending[f.account_id] = "STARTING"; else if (f.status === "ACTIVE") delete pending[f.account_id];
  const live = d.freezes.filter(f => ["STARTING", "ACTIVE", "UNDER_REVIEW"].includes(f.status));
  const judged = d.steps.filter(s => !s.reduced && s.detail?.pattern);
  const signs = [...new Set(judged.flatMap(s => s.reasons || []).filter(r => !/^(Amount|Rule): /.test(r)))];
  const unsure = [...new Set(d.steps.flatMap(s => s.unsure || []))];
  const cited = new Map();
  for (const s of d.steps) for (const e of s.evidence || []) if (e) cited.set(e, [...(cited.get(e) || []), s]);
  return { asked, pending, signs, unsure, cited, frozen: live.reduce((t, f) => t + f.amount, 0), waiting: asked.filter(r => r.state === "REQUESTED" || r.state === "APPROVAL") };
}

// ---- parts ---------------------------------------------------------------------------------------------------
function summary(d, r) {
  const c = d.case, nodes = (d.map.nodes || []), last = d.steps.at(-1);
  const claims = d.steps.filter(s => sourceOf(s) === "claim").length, proven = d.steps.filter(s => ["record", "answer"].includes(sourceOf(s))).length;
  const next = c.status !== "OPEN" ? sentence((last?.reasons || [])[0] || "The case is closed.")
    : r.waiting.length ? r.waiting.map(w => `Waiting for ${BANKS[w.bank] || w.bank} to ${w.state === "APPROVAL" ? "approve" : "answer"} a freeze of ${w.amount} Tk.`).join(" ")
      : d.freezes.some(f => f.kind === "TEMPORARY" && f.status !== "RELEASED") ? "The service will make the temporary freeze permanent once the proof is complete."
        : nodes.some(n => n.decision === "WATCH") ? "The service is watching the account and acts if the money moves." : "The service is waiting for the next answer.";
  return panel("Case summary", h("div", { class: "pad summary" },
    h("h3", {}, "What happened"), h("p", {}, c.headline || "The service has not written a headline yet."),
    r.signs.length ? [h("h3", {}, c.kind === "RELEASE" ? "What the service weighed" : "What it noticed about the accounts"), h("ul", {}, r.signs.slice(0, 5).map(x => h("li", {}, sentence(x))))] : null,
    nodes.length ? [h("h3", {}, "Connected accounts"), h("ul", { class: "accts" }, nodes.map(n => { const [k, t] = nodeState(n, r.pending); return h("li", {}, h("i", { class: "dot " + k }), h("b", {}, n.account), h("span", {}, t)); }))] : null,
    h("h3", {}, "Proven and claimed"), h("p", {}, `${proven} ${proven === 1 ? "step rests" : "steps rest"} on bank records or bank answers. ${claims ? `${claims} ${claims === 1 ? "is" : "are"} a claim read by AI from a message or file.` : "No step rests on a claim alone."}`),
    r.unsure.length ? h("div", { class: "note warn" }, h("b", {}, "Unsure about"), h("ul", {}, r.unsure.map(u => h("li", {}, sentence(u))))) : null,
    h("h3", {}, c.status === "OPEN" ? "What happens next" : "Why it was closed"), h("p", {}, next)));
}

function actions(d, r) {
  const rows = [...r.waiting.map(w => h("li", { class: "asked" }, h("div", {}, h("b", {}, w.account), h("span", {}, `${w.amount} Tk at ${BANKS[w.bank] || w.bank}`)), h("div", {}, freezeBadge(w.state), h("small", {}, `Asked ${clock(w.at)}${w.basis ? `, rule ${w.basis}` : ""}`)))),
    ...d.freezes.map(f => h("li", {}, h("div", {}, h("b", {}, f.account_id), h("span", {}, `${taka(f.amount)} at ${BANKS[f.bank] || f.bank}`)),
      h("div", {}, h("span", {}, freezeKind(f.kind), " ", freezeBadge(f.status)), h("small", {}, `${f.freeze_id}, ${clock(f.updated)}${f.basis ? `, rule ${f.basis}` : ""}`))))];
  const answered = r.asked.filter(w => ["REJECTED", "APPROVED", "REFUSED"].includes(w.state));
  return panel("Freezes and approvals", rows.length ? h("ul", { class: "acts" }, rows) : padded(h("p", { class: "soft" }, "No freeze was requested in this case.")),
    answered.length ? h("ul", { class: "acts past" }, answered.map(w => h("li", {}, h("div", {}, h("b", {}, w.account), h("span", {}, `${w.type}, ${w.amount} Tk`)), h("div", {}, freezeBadge(w.state), h("small", {}, `${clock(w.answered)}${w.why ? `, ${plain(w.why)}` : ""}`))))) : null,
    h("p", { class: "foot" }, "The service sends these requests itself under each bank's rules. Approval is the bank's own, and a request counts as a freeze only after the bank accepts it."));
}

function timeline(steps, onCorrect) {
  return h("ol", { class: "timeline" }, steps.map(s => {
    const src = sourceOf(s), [name, tone, why] = SOURCES[src];
    return h("li", { class: "from-" + src }, h("time", {}, clock(s.at)), h("div", {},
      h("div", { class: "what" }, h("b", {}, plain(s.step)), h("span", { title: why }, badge(s.actor !== "system" && BANKS[s.actor] ? `${s.actor} answered` : name, tone))),
      s.result ? h("p", {}, sentence(s.result)) : null,
      (s.reasons || []).length ? h("ul", {}, s.reasons.slice(0, 6).map(r => h("li", {}, sentence(r)))) : null,
      (s.unsure || []).length ? h("p", { class: "unsure" }, icon("circle-alert", 15), "Unsure about: " + plain(s.unsure.join("; "))) : null,
      h("div", { class: "refs" }, s.basis ? h("span", { class: "rule" }, icon("scale", 13), "Rule " + s.basis) : null, (s.evidence || []).filter(Boolean).length ? h("span", {}, "Evidence: " + s.evidence.filter(Boolean).join(", ")) : null, !s.reduced ? bankTags(s.banks) : null,
        onCorrect && s.detail?.pattern ? btn("Mark this decision wrong", () => onCorrect(s), { small: true }) : null)));
  }));
}

function evidence(d, r, state) {
  const edges = d.map.edges || [], claims = d.steps.filter(s => sourceOf(s) === "claim");
  const shown = new Set(edges.map(e => e.ref));
  const other = [...r.cited].filter(([id]) => !shown.has(id));
  const type = id => ({ TX: "Transfer", ST: "Caller's statement", AP: "Bank approval", "F-": "Caller's file" }[id.slice(0, 2)] || "Account record");
  return h("div", { class: "stack" },
    h("section", {}, h("h3", {}, "Transfers in the bank records"), h("p", { class: "soft" }, "Verified: each line was looked up at the bank."),
      dataTable({ state: state.tx ||= {}, size: 8, none: ["No transfers were traced"], rows: edges, columns: [
        { label: "Transfer", cell: e => e.to === "CASH" ? "Cash withdrawal" : e.ref || "Hidden", sort: e => e.ref },
        { label: "From", cell: e => [e.from, " ", bankTags([e.from_bank])] }, { label: "To", cell: e => e.to === "CASH" ? badge("Cash", "bad") : [e.to, " ", bankTags([e.to_bank])] },
        { label: "Time", cell: e => clock(e.at) || "–", sort: e => e.at || "" }, { label: "Amount", num: true, cell: e => taka(e.amount), sort: e => e.amount }] })),
    claims.length ? h("section", {}, h("h3", {}, "Claims read by AI"), h("p", { class: "soft" }, "Not proof by themselves: the service checks them against the records above."),
      h("ul", { class: "plainlist" }, claims.map(s => h("li", {}, h("b", {}, plain(s.step)), h("p", {}, sentence(s.result)))))) : null,
    other.length ? h("section", {}, h("h3", {}, "Other evidence used"), dataTable({ state: state.ev ||= {}, size: 8, rows: other, columns: [
      { label: "Id", cell: ([id]) => id, sort: ([id]) => id }, { label: "Type", cell: ([id]) => type(id), sort: ([id]) => type(id) },
      { label: "Used for", wide: true, cell: ([, s]) => [...new Set(s.map(x => plain(x.step)))].slice(0, 3).join("; ") }] })) : null);
}

const messages = d => d.messages.length ? h("div", { class: "stack" }, d.messages.map(m => h("article", { class: "message" }, h("header", {}, h("b", {}, m.customer || "Customer"), h("span", {}, `${BANKS[m.bank] || m.bank}, ${clock(m.at)}, ${m.message_id}`)), h("p", {}, m.text))))
  : empty("No messages in this case");

const audit = (d, state) => dataTable({ state: state.audit ||= {}, size: 12, rows: d.steps, caption: "Audit history", columns: [
  { label: "City time", cell: s => clock(s.at), sort: s => s.at || "" }, { label: "Who", cell: s => s.reduced ? "Another bank" : s.actor === "system" ? "The service" : BANKS[s.actor] || "Bank", sort: s => s.actor },
  { label: "Action", wide: true, cell: s => plain(s.step) }, { label: "Result", wide: true, cell: s => sentence(s.result).slice(0, 160) || "–" }, { label: "Rule", cell: s => s.basis || "–", sort: s => s.basis || "" }] });

async function correct(step, c, reload) {
  const { body, close } = dialog("Mark this decision wrong"), err = h("p", { class: "err", role: "alert" });
  const codes = await api("/portal/corrections").then(x => x.reason_codes).catch(e => { err.textContent = e.message; return []; });
  const reason = h("select", {}, codes.map(x => h("option", { value: x }, sentence(x.replaceAll("_", " ").toLowerCase())))), note = h("textarea", { rows: 3, required: true, minlength: 5 });
  const form = h("form", { onsubmit: async e => {
    e.preventDefault(); save.disabled = true; err.textContent = "";
    try {
      await api("/portal/corrections", { method: "POST", body: { run_key: c.run_key, case_id: c.case_id, step_id: step.id, reason_code: reason.value, note: note.value } });
      close(); toast("Correction saved"); reload();
    } catch (x) { err.textContent = x.message; save.disabled = false; }
  } }, h("p", {}, plain(step.step)), field("What was wrong", reason), field("Why", note, "The next similar case at your bank uses this. It does not undo what was already done."), err);
  const save = h("button", { class: "btn primary" }, "Save correction");
  form.append(h("div", { class: "actions" }, btn("Cancel", close), save)); fill(body, form); reason.focus();
}

// ---- page --------------------------------------------------------------------------------------------------------
export function caseView(page, runKey, caseId) {
  const officer = !isAdmin(), base = officer ? "/portal/cases" : "/admin/cases", state = {};
  const live = page.live(page.root, () => api(`${base}/${encodeURIComponent(runKey)}/${encodeURIComponent(caseId)}`), d => {
    const c = d.case, r = readCase(d), theft = c.kind === "THEFT" && !["REJECTED", "DUPLICATE"].includes(c.outcome);
    const cash = Math.max(c.escaped || 0, (d.map.nodes || []).reduce((t, n) => t + (n.cash_out || 0), 0));
    fill(page.root, 
      h("a", { class: "back", href: officer ? "#/portal/cases" : "#/admin/cases" }, icon("chevron-left", 16), "Back to cases"),
      h("div", { class: "casehead" }, h("div", {}, h("h1", {}, `Case ${c.case_id}`, caseBadge(c), c.urgent ? badge("Urgent", "bad", "triangle-alert") : null, c.unsure ? badge("Unsure", "warn") : null), h("p", { class: "lead" }, c.headline || "")),
        c.stolen ? h("div", { class: "amount" }, h("b", {}, taka(c.stolen)), h("span", {}, theft ? "reported stolen" : "in the report")) : null),
      theft && c.stolen ? moneyBar({ stolen: c.stolen, frozen: r.frozen, cash, open: c.status === "OPEN" }) : null,
      facts([["Type", kindName(c.kind)], ["Banks", bankTags(c.banks)], ["Opened", `${clock(c.opened_at)}, ${day(c.opened_at)}`], ["Closed", c.closed_at ? clock(c.closed_at) : "Still open"], ["Last step", clock(d.steps.at(-1)?.at) || "–"],
        ["Run", runName(c.run_key)], ["LLM cost", usd(c.cost) + " (estimate)"]]),
      d.scope_note ? h("p", { class: "note" }, icon("lock", 16), d.scope_note) : null,
      h("div", { class: "work" },
        h("div", { class: "stack" },
          panel("Money map", moneyMap(d.map, r.pending), h("div", { class: "legend" }, [["frozen", "Frozen"], ["asked", "Requested or starting"], ["risk", "Not frozen yet"], ["cash", "Taken as cash"], ["honest", "Honest receiver"]].map(([k, t]) => h("span", {}, h("i", { class: "dot " + k }), t)))),
          h("section", { class: "panel tabbed" }, tabs([["timeline", "Timeline", () => timeline(d.steps, officer ? s => correct(s, c, live.now) : null)], ["evidence", "Evidence", () => evidence(d, r, state)],
            ["messages", `Messages (${d.messages.length})`, () => messages(d)], ["audit", "Audit history", () => audit(d, state)]], state, "Case record"))),
        h("div", { class: "stack aside" }, summary(d, r), actions(d, r),
          c.message_to_caller ? panel("What the caller was told", padded(h("p", { class: "told" }, c.message_to_caller))) : null,
          (c.linked || []).length ? panel("Linked cases", padded(h("p", {}, "Money from these reports reached the same account."), h("div", { class: "row" }, c.linked.map(id => h("a", { class: "btn small", href: caseHref({ run_key: runKey, case_id: id }) }, `Case ${id}`))))) : null,
          (d.corrections || []).length ? panel("Officer corrections", h("ul", { class: "plainlist pad" }, d.corrections.map(x => h("li", {}, h("b", {}, sentence(x.reason_code.replaceAll("_", " ").toLowerCase())), h("p", {}, x.note), h("small", {}, `${x.officer}, ${ago(x.at)}`))))) : null,
          c.report_to_bank ? panel("Report to the bank", h("details", { class: "pad" }, h("summary", {}, "Read the full report"), h("p", { class: "told" }, c.report_to_bank))) : null)));
  });
}
