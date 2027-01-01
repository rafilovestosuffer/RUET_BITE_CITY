// One case, for both portals. It reads at three depths: the outcome in one sentence, one row per account with the
// decision and its reasons, and the full record step by step. Nothing recorded is left out; it is only ordered and folded.
import { h, fill, api, isAdmin, BANKS, taka, usd, clock, day, ago, plain, sentence, runName, caseHref } from "./core.js";
import { icon } from "./icons.js";
import { btn, badge, bankTags, panel, padded, empty, facts, field, moneyBar, caseBadge, kindName, freezeBadge, freezeKind, dataTable, dialog, tabs, toast } from "./ui.js";
import { moneyMap, nodeState } from "./moneymap.js";
import { ordered } from "./cases.js";

// ---- reading the record ------------------------------------------------------------------------------------
/** Where a step's content comes from: a bank record or answer is verified; text read by AI is only a claim. */
const SOURCES = {
  record: ["Bank record", "good", "Looked up in the bank's own records."],
  answer: ["Bank answer", "good", "The bank itself answered this."],
  claim: ["Read by AI", "warn", "AI read a message or file. It is a claim until the bank records agree."],
  rule: ["Decided by rule", "", "Fixed code decided this from the evidence and the bank's rules. AI does not decide."],
  other: ["Other bank", "", "This step belongs to another bank. You see its bank, amount and status only."],
};
export function sourceOf(s) {
  if (s.reduced) return "other";
  if (s.actor !== "system") return "answer";
  if (/^(Read the message|Caller's answer|Read the file|Joined a second message)/.test(s.step) || s.detail?.read) return "claim";
  if (/^(Looked up|Matched|Found more|Traced|The file .* matches)/.test(s.step)) return "record";
  return "rule";
}
/** The account a step is about, taken from its own text ("... on NB-6634", "Judged account OH-9829 (OHB)"). */
const accountOf = s => ((s.step || "").match(/ on ((?:BC|DW|NB|OH|SK)-[^\s,.]+)|^(?:Judged|Watched) account (\S+)/) || []).slice(1).find(Boolean) || "";
/** What kind of step it is, for the choices above the timeline. */
const kindOf = s => s.reduced ? "other" : /^(Watched account|Watching )/.test(s.step) ? "watch" : s.detail?.pattern || /^(Closed the case|Opened a case|Replied|Answered)/.test(s.step) ? "decision" : sourceOf(s);
const KINDS = [["all", "All steps"], ["decision", "Decisions"], ["answer", "Bank answers"], ["record", "Bank records"], ["claim", "Read by AI"], ["watch", "Watch reports"]];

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
  const signs = [...new Set(judged.flatMap(s => s.reasons || []).filter(r => !/^(How sure|Amount|Rule): /.test(r)))];
  // every doubt keeps the account it is about; a doubt repeated without an account (the closing step) is not listed twice
  const doubts = [], told = new Set();
  const doubt = (account, text) => { const k = text.toLowerCase(); if (told.has(account + "|" + k) || (!account && [...told].some(x => x.endsWith("|" + k)))) return; told.add(account + "|" + k); doubts.push([account, text]); };
  for (const s of d.steps) for (const u of s.unsure || []) doubt(accountOf(s), u);
  for (const n of d.map.nodes || []) for (const u of n.unsure || []) doubt(n.account, u);
  const cited = new Map();
  for (const s of d.steps) for (const e of s.evidence || []) if (e) cited.set(e, [...(cited.get(e) || []), s]);
  return { asked, pending, signs, doubts, cited, frozen: live.reduce((t, f) => t + f.amount, 0), waiting: asked.filter(r => r.state === "REQUESTED" || r.state === "APPROVAL") };
}

// ---- parts ---------------------------------------------------------------------------------------------------
/** The case in one sentence: why it ended as it did, or what the service is waiting for. */
function outcome(d, r) {
  const c = d.case, nodes = d.map.nodes || [];
  if (c.status !== "OPEN") {
    const closing = [...d.steps].reverse().find(s => !s.reduced && /^Closed the case/.test(s.step || ""));
    const why = (closing?.reasons || []).slice(0, 3).map(sentence).map(x => (/[.!?]$/.test(x) ? x : x + "."));
    return why.length ? ["Why it ended this way", why.join(" ")] : null;
  }
  return ["What happens next", r.waiting.length ? r.waiting.map(w => `Waiting for ${BANKS[w.bank] || w.bank} to ${w.state === "APPROVAL" ? "approve" : "answer"} a freeze of ${w.amount} Tk.`).join(" ")
    : d.freezes.some(f => f.kind === "TEMPORARY" && f.status !== "RELEASED") ? "The service will make the temporary freeze permanent once the proof is complete."
      : nodes.some(n => n.decision === "WATCH") ? "The service is watching the account and acts if the money moves." : "The service is waiting for the next answer."];
}

/** The plan the service keeps for the case: what it is after, what it waits for, what comes next, and each change of plan with its cause. */
function planPanel(d, state) {
  const p = d.plan;
  if (!p?.goal) return null;
  const open = p.stage !== "Closed", list = (title, rows, none) => h("div", {}, h("h3", {}, title), rows.length ? h("ul", {}, rows.map(x => h("li", { class: x.reduced ? "soft" : "" }, sentence(x.text)))) : h("p", { class: "soft" }, none));
  const changed = p.revisions || [], details = changed.length ? h("details", { class: "pad planlog", open: state.planOpen ?? open, ontoggle: e => { state.planOpen = e.target.open; } },
    h("summary", {}, `The plan changed ${changed.length === 1 ? "once" : changed.length + " times"}: see what changed it`),
    h("ol", { class: "changes" }, changed.map(r => h("li", {}, h("time", {}, clock(r.at)), h("div", {},
      h("p", {}, h("b", {}, "Because: "), r.because.map(x => sentence(x.text)).join("; ")),
      h("ul", {}, r.changes.map(x => h("li", {}, x.account ? h("b", {}, x.account + ": ") : null, x.was === "not in the case" ? "new, " : x.was ? [h("s", {}, plain(x.was)), " → "] : null, plain(x.now))))))))) : null;
  return panel(["The plan", "list-checks"], h("div", { class: "pad" }, h("p", {}, h("b", {}, "Goal. "), p.goal),
    open ? h("p", { class: "soft" }, `Now: ${p.stage.toLowerCase()}.${p.close_by ? ` To be closed by ${clock(p.close_by)}.` : ""}`) : changed.length ? null : h("p", { class: "soft" }, "The first plan held: nothing that happened made the service change it.")),
    open ? h("div", { class: "pad summary planrow" }, list("Waiting for", p.waiting, "No bank owes an answer."), list("Still missing", p.missing, "Nothing is missing from the caller."), list("Next", p.next, "Look again when the next event arrives.")) : null, details);
}

/** One row per account the money reached: what was decided, how sure, why, under which rule, on which evidence. */
function decisions(d, r, jump, onCorrect) {
  const last = new Map();   // account -> the latest step that judged it
  for (const s of d.steps) if (!s.reduced && s.detail?.pattern && accountOf(s)) last.set(accountOf(s), s);
  const rows = (d.map.nodes || []).map(n => {
    const s = n.reduced ? null : last.get(n.account), [state, text] = nodeState(n, r.pending);
    const sure = (s?.reasons || []).map(x => x.match(/^How sure: (\w+)(?:\s*\((.*)\))?\.?$/i)).find(Boolean);
    const why = s ? s.reasons.filter(x => !/^(How sure|Amount|Rule): /.test(x)) : n.decision === "NO_FREEZE" ? n.honest || [] : n.signs || [];
    // a masked account of another bank shares its short name with its neighbours, so its freeze is found by bank and amount instead
    const mine = f => (n.reduced ? f.bank === n.bank && n.frozen > 0 && f.amount === n.frozen : f.account_id === n.account);
    const freeze = d.freezes.find(f => mine(f) && f.status !== "RELEASED") || d.freezes.find(mine);
    return { n, s, state, text, sure, why, freeze, rejected: r.asked.filter(w => w.account === n.account && w.state === "REJECTED") };
  });
  if (!rows.length) return null;
  const word = x => x.state === "frozen" ? `Frozen ${taka(x.n.frozen)}` : x.state === "honest" ? "Not frozen: honest receiver"
    : x.state === "risk" ? `${x.n.decision === "WATCH" ? "Watched, not frozen" : "Not frozen yet"} (${taka(x.n.resting)})` : x.text;
  return panel(["Decisions, account by account", "scale"], dataTable({ size: 12, rows, caption: "Decisions, account by account", columns: [
    { label: "Account", cell: x => h("span", { class: "two" }, h("span", {}, h("b", {}, x.n.account), " ", bankTags([x.n.bank])), h("small", {}, `received ${taka(x.n.received)}`)) },
    { label: "Decision", cell: x => h("span", { class: "two decided" }, h("span", { class: "tags" }, badge(word(x), { frozen: "good", asked: "pending", risk: "warn", cash: "bad" }[x.state] || ""), x.state === "frozen" && x.n.freeze_kind ? freezeKind(x.n.freeze_kind) : null),
      x.n.correction ? badge("Officer correction applied", "info") : null,
      x.rejected.length ? h("small", {}, `First request rejected (${plain(x.rejected[0].why) || "no reason given"}), then corrected`) : null) },
    { label: "How sure", cell: x => x.sure ? h("span", { title: sentence(x.sure[2] || "") }, badge(sentence(x.sure[1]), { high: "info", medium: "warn", low: "" }[x.sure[1].toLowerCase()] || "")) : h("span", { class: "soft" }, "–") },
    { label: "Why", wide: true, cell: x => x.n.reduced ? h("span", { class: "soft" }, `The reasons stay with ${BANKS[x.n.bank] || x.n.bank}. You see the amount and the status.`)
      : x.why.length ? h("ul", { class: "why" }, x.why.slice(0, 2).map(t => h("li", {}, sentence(t))), x.why.length > 2 ? h("li", { class: "soft" }, `${x.why.length - 2} more in the step`) : null) : h("span", { class: "soft" }, "–") },
    { label: "Rule and evidence", cell: x => h("span", { class: "two" }, (x.freeze?.basis || x.s?.basis) ? h("span", { class: "rule" }, icon("scale", 13), "Rule " + (x.freeze?.basis || x.s.basis)) : h("span", { class: "soft" }, x.n.reduced ? "–" : "No rule needed"),
      x.s ? h("small", { class: "ids" }, (x.s.evidence || []).filter(Boolean).slice(0, 4).join(", ")) : null) },
    { label: "Record", cell: x => x.s ? h("span", { class: "row" }, btn("See the step", () => jump(x.s.id), { small: true }), onCorrect ? btn("Mark wrong", () => onCorrect(x.s), { small: true }) : null) : h("span", { class: "soft" }, "–") }] }),
    h("p", { class: "foot" }, "One row per account the reported money reached. The service freezes an amount, never a whole account. Each row is the latest decision; the timeline below keeps every step."));
}

function summary(d, r) {
  const c = d.case;
  const claims = d.steps.filter(s => sourceOf(s) === "claim").length, proven = d.steps.filter(s => ["record", "answer"].includes(sourceOf(s))).length;
  return panel(["How far it can be trusted", "shield-check"], h("div", { class: "pad summary" },
    h("h3", {}, "Proven and claimed"), h("p", {}, `${proven} ${proven === 1 ? "step rests" : "steps rest"} on bank records or bank answers. ${claims ? `${claims} ${claims === 1 ? "is" : "are"} a claim read by AI from a message or file.` : "No step rests on a claim alone."}`),
    r.doubts.length ? h("div", { class: "note warn" }, h("b", {}, "Unsure about"), h("ul", {}, r.doubts.map(([a, u]) => h("li", {}, a ? h("b", {}, a + ": ") : null, a ? plain(u) : sentence(u))))) : h("p", { class: "soft" }, "The service recorded no doubt in this case."),
    !(d.map.nodes || []).length && r.signs.length ? [h("h3", {}, c.kind === "RELEASE" ? "What the service weighed" : "What it noticed"), h("ul", {}, r.signs.slice(0, 5).map(x => h("li", {}, sentence(x))))] : null));
}

function actions(d, r) {
  const rows = [...r.waiting.map(w => h("li", { class: "asked" }, h("div", {}, h("b", {}, w.account), h("span", {}, `${w.amount} Tk at ${BANKS[w.bank] || w.bank}`)), h("div", {}, freezeBadge(w.state), h("small", {}, `Asked ${clock(w.at)}${w.basis ? `, rule ${w.basis}` : ""}`)))),
    ...d.freezes.map(f => h("li", {}, h("div", {}, h("b", {}, f.account_id), h("span", {}, `${taka(f.amount)} at ${BANKS[f.bank] || f.bank}`)),
      h("div", {}, h("span", {}, freezeKind(f.kind), " ", freezeBadge(f.status)), h("small", {}, `${f.freeze_id}, ${clock(f.updated)}${f.basis ? `, rule ${f.basis}` : ""}`))))];
  const answered = r.asked.filter(w => ["REJECTED", "APPROVED", "REFUSED"].includes(w.state));
  return panel(["Freezes and approvals", "snowflake"], rows.length ? h("ul", { class: "acts" }, rows) : padded(h("p", { class: "soft" }, "No freeze was requested in this case.")),
    answered.length ? h("ul", { class: "acts past" }, answered.map(w => h("li", {}, h("div", {}, h("b", {}, w.account), h("span", {}, `${w.type}, ${w.amount} Tk`)), h("div", {}, freezeBadge(w.state), h("small", {}, `${clock(w.answered)}${w.why ? `, ${plain(w.why)}` : ""}`))))) : null,
    h("p", { class: "foot" }, "The service sends these requests itself under each bank's rules. Approval is the bank's own, and a request counts as a freeze only after the bank accepts it."));
}

/** The full record in order. Choices above it narrow it to one kind of step; a run of other banks' steps folds into one line. */
function timeline(steps, onCorrect, state) {
  state.unfolded ||= new Set(); state.more ||= new Set(); state.born ||= {};
  if (state.base == null) state.base = Math.max(0, ...steps.map(s => s.id));
  for (const s of steps) if (s.id > state.base && !state.born[s.id]) state.born[s.id] = Date.now();   // arrived while the page was open
  const list = h("ol", { class: "timeline" }), bar = h("div", { class: "chips", role: "group", "aria-label": "Steps to show" });
  const row = s => {
    const src = sourceOf(s), [name, tone, why] = SOURCES[src], reasons = s.reduced ? [] : s.reasons || [], all = state.more.has(s.id), shown = reasons.length > 4 && !all ? 3 : reasons.length;
    return h("li", { id: "step-" + s.id, class: "from-" + src + (Date.now() - (state.born[s.id] || 0) < 15000 ? " new" : "") }, h("time", {}, clock(s.at)), h("div", {},
      h("div", { class: "what" }, h("b", {}, plain(s.step)), h("span", { title: why }, badge(s.actor !== "system" && BANKS[s.actor] ? `${s.actor} answered` : name, tone))),
      s.result ? h("p", {}, sentence(s.result)) : null,
      reasons.length ? h("ul", {}, reasons.slice(0, shown).map(r => h("li", {}, sentence(r)))) : null,
      reasons.length > 4 ? h("button", { type: "button", class: "linkish", "aria-expanded": String(all), onclick: () => { all ? state.more.delete(s.id) : state.more.add(s.id); draw(); } }, all ? "Show fewer reasons" : `Show ${reasons.length - shown} more reasons`) : null,
      (s.unsure || []).length ? h("p", { class: "unsure" }, icon("circle-alert", 15), "Unsure about: " + plain(s.unsure.join("; "))) : null,
      h("div", { class: "refs" }, s.basis ? h("span", { class: "rule" }, icon("scale", 13), "Rule " + s.basis) : null, (s.evidence || []).filter(Boolean).length ? h("span", {}, "Evidence: " + s.evidence.filter(Boolean).join(", ")) : null, !s.reduced ? bankTags(s.banks) : null,
        onCorrect && s.detail?.pattern ? btn("Mark this decision wrong", () => onCorrect(s), { small: true }) : null)));
  };
  const fold = group => {
    const open = state.unfolded.has(group[0].id), names = [...new Set(group.flatMap(s => s.banks || []))].map(b => BANKS[b] || b), tally = new Map();
    for (const s of group) tally.set(s.result || "recorded", (tally.get(s.result || "recorded") || 0) + 1);
    return h("li", { class: "from-other fold" }, h("time", {}, clock(group[0].at)), h("div", {}, h("div", { class: "what" }, h("b", {}, `${group.length} steps at ${names.join(", ")}`), h("span", { title: SOURCES.other[2] }, badge("Other banks"))),
      h("p", {}, [...tally].map(([k, n]) => `${n} ${plain(k)}`).join(", ") + ". These steps belong to other banks: you see the bank, the amount and the status only."),
      h("button", { type: "button", class: "linkish", "aria-expanded": String(open), onclick: () => { open ? state.unfolded.delete(group[0].id) : state.unfolded.add(group[0].id); draw(); } }, open ? "Hide these steps" : "Show these steps")));
  };
  const draw = () => {
    const show = KINDS.some(([k]) => k === state.show) ? state.show : "all", rows = [];
    if (show !== "all") steps.filter(s => kindOf(s) === show).forEach(s => rows.push(row(s)));
    else for (let i = 0; i < steps.length; i++) {
      let j = i; while (steps[i].reduced && j + 1 < steps.length && steps[j + 1].reduced) j++;
      const group = steps.slice(i, j + 1);
      if (group.length >= 3) rows.push(fold(group));
      if (group.length < 3 || state.unfolded.has(group[0].id)) group.forEach(s => rows.push(row(s)));
      i = j;
    }
    fill(list, rows.length ? rows : h("li", { class: "soft" }, "No step of this kind in the case."));
    fill(bar, KINDS.map(([k, text]) => { const n = k === "all" ? steps.length : steps.filter(s => kindOf(s) === k).length; return n || k === show ? h("button", { type: "button", class: "chip", "aria-pressed": String(k === show), onclick: () => { state.show = k; draw(); } }, `${text} (${n})`) : null; }));
  };
  draw();
  return h("div", {}, bar, list);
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
  const officer = !isAdmin(), base = officer ? "/portal/cases" : "/admin/cases", state = {}, home = officer ? "#/portal/cases" : "#/admin/cases";
  // previous and next case of the same run, in the order of the case list, so a run can be read case by case
  const nav = h("div", { class: "row casenav" });
  api(`${base}?run=${encodeURIComponent(runKey)}`).then(list => {
    const all = ordered(list), i = all.findIndex(x => x.case_id === caseId);
    if (i < 0 || !page.alive) return;
    const go = (c, text) => c ? h("a", { class: "btn small", href: caseHref(c) }, text) : h("button", { type: "button", class: "btn small", disabled: true }, text);
    fill(nav, h("span", { class: "soft" }, `Case ${i + 1} of ${all.length} in ${runName(runKey)}`), go(all[i - 1], "Previous case"), go(all[i + 1], "Next case"));
  }).catch(() => {});
  /** Open the timeline on every step and bring one step into view. */
  const jump = id => {
    state.show = "all"; document.getElementById("tab-timeline")?.click();
    const li = document.getElementById("step-" + id); if (!li) return;
    li.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    li.classList.add("mark"); setTimeout(() => li.classList.remove("mark"), 4000);
  };
  const live = page.live(page.root, () => api(`${base}/${encodeURIComponent(runKey)}/${encodeURIComponent(caseId)}`), d => {
    const c = d.case, r = readCase(d), theft = c.kind === "THEFT" && !["REJECTED", "DUPLICATE"].includes(c.outcome);
    const cash = Math.max(c.escaped || 0, (d.map.nodes || []).reduce((t, n) => t + (n.cash_out || 0), 0)), out = outcome(d, r), mark = officer ? s => correct(s, c, live.now) : null;
    fill(page.root,
      h("div", { class: "caserow" }, h("a", { class: "back", href: home }, icon("chevron-left", 16), "Back to cases"), nav),
      h("section", { class: "panel casetop" }, h("div", { class: "casehead" }, h("div", {}, h("h1", {}, `Case ${c.case_id}`, caseBadge(c), c.urgent ? badge("Urgent", "bad", "triangle-alert") : null, c.unsure ? badge("Unsure", "warn") : null,
        (c.linked || []).map(id => h("a", { class: "badge info", href: caseHref({ run_key: runKey, case_id: id }), title: "Money from both reports reached the same account" }, `Linked to ${id}`))), h("p", { class: "lead" }, c.headline || "")),
        c.stolen ? h("div", { class: "amount" }, h("b", {}, taka(c.stolen)), h("span", {}, c.unconfirmed ? "found in the customer's records, not confirmed by them" : theft ? "reported stolen" : "in the report")) : null),
      theft && c.stolen ? moneyBar({ stolen: c.stolen, frozen: r.frozen, cash, open: c.status === "OPEN" }) : null,
      out ? h("p", { class: "verdict" }, h("b", {}, out[0] + ". "), out[1]) : null,
      facts([["Type", kindName(c.kind)], ["Banks", bankTags(c.banks)], ["Opened", `${clock(c.opened_at)}, ${day(c.opened_at)}`], ["Closed", c.closed_at ? clock(c.closed_at) : "Still open"], ["Last step", clock(d.steps.at(-1)?.at) || "–"],
        c.frozen_at_close != null && c.frozen_at_close !== c.frozen ? ["Frozen when closed / now", `${taka(c.frozen_at_close)} / ${taka(c.frozen)}`] : null,
        ["Run", runName(c.run_key)], ["LLM cost", usd(c.cost) + " (estimate)"]])),
      d.scope_note ? h("p", { class: "note" }, icon("lock", 16), d.scope_note) : null,
      h("div", { class: "stack" },
        planPanel(d, state),
        decisions(d, r, jump, mark),
        panel(["Money map", "activity"], moneyMap(d.map, r.pending), h("div", { class: "legend" }, [["frozen", "Frozen"], ["asked", "Requested or starting"], ["risk", "Not frozen yet"], ["cash", "Taken as cash"], ["honest", "Honest receiver"]].map(([k, t]) => h("span", {}, h("i", { class: "dot " + k }), t)))),
        h("div", { class: "work" },
          h("section", { class: "panel tabbed" }, tabs([["timeline", `Timeline (${d.steps.length})`, () => timeline(d.steps, mark, state)], ["evidence", "Evidence", () => evidence(d, r, state)],
            ["messages", `Messages (${d.messages.length})`, () => messages(d)], ["audit", "Audit history", () => audit(d, state)]], state, "Case record")),
          h("div", { class: "stack aside" }, summary(d, r), actions(d, r),
            c.message_to_caller ? panel(["What the caller was told", "mail"], padded(h("p", { class: "told" }, c.message_to_caller))) : null,
            (c.linked || []).length ? panel(["Linked cases", "link-2"], padded(h("p", {}, "Money from these reports reached the same account."), h("div", { class: "row" }, c.linked.map(id => h("a", { class: "btn small", href: caseHref({ run_key: runKey, case_id: id }) }, `Case ${id}`))))) : null,
            (d.corrections || []).length ? panel(["Officer corrections", "message-square-warning"], h("ul", { class: "plainlist pad" }, d.corrections.map(x => h("li", {}, h("b", {}, sentence(x.reason_code.replaceAll("_", " ").toLowerCase())), h("p", {}, x.note), h("small", {}, `${x.officer}, ${ago(x.at)}`))))) : null,
            c.report_to_bank ? panel(["Report to the bank", "file-text"], h("details", { class: "pad" }, h("summary", {}, "Read the full report"), h("p", { class: "told" }, c.report_to_bank))) : null))));
  });
}
