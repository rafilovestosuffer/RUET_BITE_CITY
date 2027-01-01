// One case: header, step-by-step timeline, money map, freezes, messages. Used by both panels.
import { h, api, session, taka, usd, clock, chip, bankChips, outcomeChip, table, num } from "./ui.js";

const BANK_ORDER = ["BCB", "DOEL", "NEON", "OHB", "SKY", "CASH"];
const COLORS = { frozen: "#1d5fbf", escaped: "#b42318", moving: "#c77700", honest: "#137a4b", victim: "#3b3a8f", passed: "#667085" };

export function moneyMap(graph) {
  const nodes = graph.nodes || [], edges = graph.edges || [];
  if (!edges.length) return h("div", { class: "soft small" }, "No money movement traced in this case.");
  // Nodes are keyed by an opaque id from the server, never by the label: two masked accounts stay two nodes.
  const key = (id, label) => id || label;
  const known = new Set(nodes.map(n => key(n.id, n.account)));
  const senderEdges = edges.filter(e => !known.has(key(e.from_id, e.from)));
  const senders = [...new Map(senderEdges.map(e => [key(e.from_id, e.from), e])).values()];
  const cashEdge = edges.find(e => e.to === "CASH");
  const all = [
    ...senders.map(e => ({ id: key(e.from_id, e.from), account: e.from, bank: e.from_bank, hop: 0, victim: true })),
    ...nodes.map(n => ({ ...n, id: key(n.id, n.account) })),
    ...(cashEdge ? [{ id: key(cashEdge.to_id, "CASH"), account: "CASH", bank: "CASH", hop: Math.max(...nodes.map(n => n.hop), 1) + 1, cash: true }] : []),
  ];
  const lanes = BANK_ORDER.filter(b => all.some(n => n.bank === b));
  const hops = Math.max(...all.map(n => n.hop));
  // a lane grows with the number of accounts stacked in one column of it, so nodes never overlap
  const slot = {}, stack = {};
  for (const n of all) { const k = n.bank + ":" + n.hop; slot[k] = (slot[k] || 0) + 1; n.slot = slot[k] - 1; stack[n.bank] = Math.max(stack[n.bank] || 1, slot[k]); }
  const laneH = b => 50 + stack[b] * 36, laneY = {};
  let H = 6; for (const b of lanes) { laneY[b] = H; H += laneH(b) + 6; }
  const W = 640, left = 56, colW = (W - left - 110) / Math.max(hops, 1);
  const pos = {};
  for (const n of all) pos[n.id] = { x: left + 50 + n.hop * colW, y: laneY[n.bank] + 38 + n.slot * 36 };
  const ns = "http://www.w3.org/2000/svg";
  const s = (tag, attrs, text) => { const el = document.createElementNS(ns, tag); for (const k in attrs) el.setAttribute(k, attrs[k]); if (text != null) el.textContent = text; return el; };
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "map", width: "100%" });
  svg.append(s("defs", {}));
  svg.firstChild.innerHTML = '<marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="#667085"/></marker>';
  lanes.forEach((b, i) => {
    svg.append(s("rect", { x: 0, y: laneY[b], width: W, height: laneH(b), rx: 8, fill: i % 2 ? "#f7f8fb" : "#fbfbfe", stroke: "#e3e6ee" }));
    svg.append(s("text", { x: 10, y: laneY[b] + 18, fill: "#3b3a8f", "font-weight": 700 }, b));
  });
  for (const e of edges) {
    const a = pos[key(e.from_id, e.from)], b = pos[key(e.to_id, e.to)]; if (!a || !b) continue;
    const toCash = e.to === "CASH", mx = (a.x + b.x) / 2;
    svg.append(s("path", { d: `M${a.x + 46} ${a.y} C ${mx} ${a.y}, ${mx} ${b.y}, ${b.x - 48} ${b.y}`, fill: "none", stroke: toCash ? COLORS.escaped : "#667085", "stroke-width": 1.6, "marker-end": "url(#arr)", "stroke-dasharray": toCash ? "5 3" : "" }));
    svg.append(s("text", { x: mx, y: (a.y + b.y) / 2 - 5, "text-anchor": "middle", fill: toCash ? COLORS.escaped : "#344054" }, Number(e.amount).toLocaleString("en-US")));
  }
  for (const n of all) {
    const p = pos[n.id];
    const state = n.victim ? "victim" : n.cash ? "escaped" : n.frozen > 0 ? "frozen" : n.decision === "NO_FREEZE" ? "honest" : n.resting > 0 ? "moving" : "passed";
    const color = COLORS[state];
    svg.append(s("rect", { x: p.x - 46, y: p.y - 13, width: 92, height: 26, rx: 6, fill: "#fff", stroke: color, "stroke-width": 2 }));
    svg.append(s("text", { x: p.x, y: p.y - 1, "text-anchor": "middle", "font-weight": 600, fill: "#1c2333" }, (n.frozen > 0 ? "\uD83D\uDD12 " : "") + n.account));
    const sub = n.victim ? "victim" : n.cash ? "cash out" : n.frozen > 0 ? `${n.freeze_kind === "TEMPORARY" ? "temporary" : "frozen"} ${Number(n.frozen).toLocaleString("en-US")}` : n.decision === "NO_FREEZE" ? "honest receiver" : n.resting > 0 ? `holds ${Number(n.resting).toLocaleString("en-US")}` : "passed on";
    svg.append(s("text", { x: p.x, y: p.y + 10, "text-anchor": "middle", fill: color, "font-size": 10 }, sub));
  }
  const frozen = nodes.reduce((a, n) => a + (n.frozen || 0), 0), cash = nodes.reduce((a, n) => a + (n.cash_out || 0), 0);
  return h("div", {}, h("div", { class: "row small" }, chip("frozen " + taka(frozen), "info"), chip("taken out as cash " + taka(cash), cash ? "bad" : "")), svg,
    h("div", { class: "legend" }, ...[["victim", "Victim"], ["frozen", "Frozen"], ["moving", "Still there, not frozen"], ["passed", "Passed on (followed further)"], ["escaped", "Taken out as cash"], ["honest", "Honest receiver, not frozen"]]
      .map(([k, t]) => h("span", {}, h("i", { style: `background:${COLORS[k]}` }), t))));
}

function timeline(steps, officer, onCorrect) {
  return h("div", { class: "timeline" }, steps.map(s => h("div", { class: "tl" + (s.reduced ? " reduced" : "") },
    h("div", { class: "time" }, clock(s.at)),
    h("div", { class: "rail" }, h("span", { class: "dot " + (s.actor === "system" ? "" : s.actor === "city" ? "city" : "bank") })),
    h("div", { class: "body" },
      h("div", { class: "what" }, s.step, " ", s.actor !== "system" ? chip(s.actor) : null, (s.banks || []).length && !s.reduced ? bankChips(s.banks) : null),
      s.result ? h("div", { class: "res" }, s.result) : null,
      (s.reasons || []).length ? h("ul", {}, s.reasons.slice(0, 6).map(r => h("li", {}, r))) : null,
      s.basis ? h("span", {}, chip("rule " + s.basis, "brand mono")) : null,
      (s.evidence || []).map(e => chip(e, "mono")),
      (s.unsure || []).length ? h("div", { class: "unsure" }, "Unsure about: " + s.unsure.join("; ")) : null,
      officer && s.detail && s.detail.pattern ? h("div", {}, h("button", { class: "mini", onclick: () => onCorrect(s) }, "Mark this decision wrong")) : null))));
}

export async function caseView(root, runKey, caseId, back) {
  const officer = session.user.role === "officer";
  const base = officer ? "/portal/cases/" : "/admin/cases/";
  let timer = null;
  const dialog = h("dialog", {});
  async function correct(step) {
    const codes = (await api("/portal/corrections")).reason_codes;
    const sel = h("select", {}, codes.map(c => h("option", { value: c }, c.replaceAll("_", " ").toLowerCase())));
    const note = h("textarea", { rows: 3, placeholder: "Why was it wrong? The next similar case at your bank will use this." });
    const err = h("div", { class: "err" });
    dialog.replaceChildren(h("h2", {}, "Mark decision as wrong"), h("p", { class: "soft small" }, step.step),
      h("label", {}, "Reason code", sel), h("div", { style: "height:8px" }), h("label", {}, "Note", note), err,
      h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
        try { await api("/portal/corrections", { method: "POST", body: { run_key: runKey, case_id: caseId, step_id: step.id, reason_code: sel.value, note: note.value } }); dialog.close(); load(); }
        catch (e) { err.textContent = e.message; }
      } }, "Save correction"), h("button", { onclick: () => dialog.close() }, "Cancel")));
    dialog.showModal();
  }
  async function load() {
    let d;
    try { d = await api(base + encodeURIComponent(runKey) + "/" + encodeURIComponent(caseId)); }
    catch (e) { root.replaceChildren(h("div", { class: "note bad" }, e.message), h("a", { onclick: back }, "Back")); return; }
    const c = d.case;
    root.replaceChildren(...[dialog,
      h("div", { class: "top" }, h("div", {}, h("a", { onclick: back }, "\u2190 Back to worklist"),
        h("h1", {}, `Case ${c.case_id} `, outcomeChip(c), " ", chip(c.kind.toLowerCase()), c.urgent ? chip("urgent", "bad") : null, c.unsure ? chip("unsure", "warn") : null),
        h("div", { class: "soft" }, c.headline || ""))),
      d.scope_note ? h("div", { class: "note" }, d.scope_note) : null,
      h("div", { class: "grid g5" },
        h("div", { class: "stat" }, h("b", {}, taka(c.stolen)), h("span", {}, "reported stolen")),
        h("div", { class: "stat" }, h("b", {}, taka(c.frozen)), h("span", {}, "frozen")),
        h("div", { class: "stat" }, h("b", {}, taka(c.escaped)), h("span", {}, "taken out as cash")),
        h("div", { class: "stat" }, h("b", {}, usd(c.cost)), h("span", {}, "estimated LLM cost of this case")),
        h("div", { class: "stat" }, h("b", {}, clock(c.opened_at) + (c.closed_at ? " \u2192 " + clock(c.closed_at) : "")), h("span", {}, "opened \u2192 closed (city time)"))),
      h("div", { style: "height:14px" }),
      h("div", { class: "split" },
        h("div", { class: "panel" }, h("h2", {}, "What the system did, step by step"), timeline(d.steps, officer, correct)),
        h("div", {},
          h("div", { class: "panel" }, h("h2", {}, "Money map"), moneyMap(d.map)),
          (d.map.nodes || []).length ? h("div", { class: "panel" }, h("h2", {}, "Accounts the money reached, and why each was or was not frozen"),
            table(["Account", "Bank", { t: "Received", cls: "num" }, { t: "Still there", cls: "num" }, "Decision", "Signs"],
              d.map.nodes.map(n => ({ cells: [h("div", {}, h("b", {}, n.account), h("div", { class: "soft small" }, `hop ${n.hop}${n.type ? " \u00b7 " + n.type.toLowerCase() : ""}`)), chip(n.bank, "brand"),
                num(taka(n.received)), num(taka(n.resting)),
                chip({ FREEZE: n.frozen > 0 ? "frozen " + taka(n.frozen) : "freeze", NO_FREEZE: "not frozen: honest receiver", WATCH: "watched" }[n.decision] || "-", { FREEZE: "info", NO_FREEZE: "good", WATCH: "warn" }[n.decision] || ""),
                n.reduced ? h("span", { class: "soft small" }, "another bank's account: signs not shown") : h("div", { class: "small" },
                  (n.signs || []).map(x => h("div", {}, "\u26a0 " + x)), (n.honest || []).map(x => h("div", { style: "color:var(--good)" }, "\u2713 " + x)),
                  (n.unsure || []).map(x => h("div", { class: "unsure" }, "unsure: " + x)), n.correction ? chip("officer correction #" + n.correction + " applied", "warn") : null)] })))) : null,
          h("div", { class: "panel" }, h("h2", {}, "Freezes"), table(["Freeze", "Account", "Bank", { t: "Amount", cls: "num" }, "Kind", "Status", "Rule"],
            d.freezes.map(f => ({ cells: [f.freeze_id, f.account_id, f.bank, num(taka(f.amount)), chip(f.kind.toLowerCase(), f.kind === "PERMANENT" ? "good" : "warn"), chip(f.status.toLowerCase().replace("_", " ")), chip(f.basis || "-", "brand mono")] })))),
          h("div", { class: "panel" }, h("h2", {}, "Messages in this case"), d.messages.map(m => h("div", { style: "margin-bottom:8px" },
            h("div", { class: "small soft" }, `${m.message_id} \u00b7 ${m.bank} \u00b7 ${clock(m.at)} \u00b7 ${m.customer}`), h("pre", { class: "text" }, m.text)))),
          c.message_to_caller ? h("div", { class: "panel" }, h("h2", {}, "What the caller was told"), h("pre", { class: "text" }, c.message_to_caller)) : null,
          c.report_to_bank ? h("div", { class: "panel" }, h("h2", {}, "Report to the bank"), h("pre", { class: "text" }, c.report_to_bank)) : null,
          (c.linked || []).length ? h("div", { class: "panel" }, h("h2", {}, "Linked cases"), h("div", { class: "soft small" }, "Money from these reports reached the same account."),
            c.linked.map(id => h("a", { style: "margin-right:10px", onclick: () => { clearInterval(timer); caseView(root, runKey, id, back); } }, id))) : null,
          (d.corrections || []).length ? h("div", { class: "panel" }, h("h2", {}, "Officer corrections on this case"),
            d.corrections.map(x => h("div", { class: "small" }, chip("#" + x.id), chip(x.reason_code.replaceAll("_", " ").toLowerCase(), "warn"), " ", x.note))) : null))].filter(Boolean));
    if (c.status !== "OPEN" && timer) { clearInterval(timer); timer = null; }
  }
  await load();
  timer = setInterval(() => { if (!document.body.contains(root) || dialog.open) return; load(); }, 4000);
  return () => clearInterval(timer);
}
