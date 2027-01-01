// The money map: one lane per bank, time runs left to right. It draws only accounts and transfers in the case record.
import { h, BANKS, count, taka } from "./core.js";

const ORDER = ["BCB", "DOEL", "NEON", "OHB", "SKY"];
const BOX = { w: 156, h: 50 }, LEFT = 92, W = 940;
const NS = "http://www.w3.org/2000/svg";
const s = (tag, attrs, ...kids) => { const el = document.createElementNS(NS, tag); for (const k in attrs) if (attrs[k] != null) el.setAttribute(k, attrs[k]); el.append(...kids); return el; };

/** Accounts of other banks arrive with a shortened name, but the server gives every account its own opaque id
 *  (`id`, `from_id`, `to_id`), so two masked accounts stay two boxes. Older records without ids fall back to the name. */
function merge(graph) {
  const nodes = new Map();
  for (const e of graph.edges || []) { e.a = e.from_id || e.from; e.b = e.to === "CASH" ? "CASH" : (e.to_id || e.to); }
  for (const n of graph.nodes || []) {
    const key = n.id || n.account, old = nodes.get(key);
    if (!old) nodes.set(key, { ...n, key, several: 1 });
    else { old.several += 1; old.hop = Math.min(old.hop, n.hop); for (const k of ["received", "resting", "moved", "cash_out", "frozen"]) old[k] = (old[k] || 0) + (n[k] || 0); }
  }
  for (const e of graph.edges || []) if (!nodes.has(e.a)) nodes.set(e.a, { account: e.from, key: e.a, bank: e.from_bank, hop: 0, victim: true });
  for (const e of graph.edges || []) if (e.to !== "CASH" && !nodes.has(e.b)) nodes.set(e.b, { account: e.to, key: e.b, bank: e.to_bank, hop: (nodes.get(e.a)?.hop || 0) + 1, untraced: true });
  return [...nodes.values()].filter(n => ORDER.includes(n.bank));
}

export function nodeState(n, pending = {}) {
  if (n.victim) return ["victim", "Caller's account"];
  if (n.untraced) return ["passed", "Not followed"];
  if (n.decision === "NO_FREEZE") return ["honest", "Honest, not frozen"];
  if (n.frozen > 0) return [pending[n.account] === "STARTING" ? "asked" : "frozen", (pending[n.account] === "STARTING" ? "Freeze starting " : "Frozen ") + count(n.frozen)];
  if (pending[n.account]) return ["asked", pending[n.account] === "APPROVAL" ? "Waits for approval" : "Freeze requested"];
  if (n.resting > 0) return ["risk", (n.decision === "WATCH" ? "Watched " : "Holds ") + count(n.resting)];
  return n.cash_out ? ["cash", "All taken as cash"] : ["passed", "Passed on"];
}

export function moneyMap(graph, pending = {}) {
  const nodes = merge(graph), edges = graph.edges || [];
  if (!edges.length) return h("p", { class: "soft pad" }, "No money movement was traced in this case.");
  const hops = Math.max(...nodes.map(n => n.hop), 1), step = Math.min((W - LEFT - BOX.w - 24) / hops, 300);
  const lanes = [], pos = {};
  let y = 0;
  for (const bank of ORDER.filter(b => nodes.some(n => n.bank === b))) {
    const mine = nodes.filter(n => n.bank === bank), used = {};
    for (const n of mine) { const i = used[n.hop] = (used[n.hop] ?? -1) + 1; pos[n.key] = { x: LEFT + n.hop * step, y: y + 14 + i * (BOX.h + 24), n }; }
    const height = Math.max(...Object.values(used).map(i => i + 1)) * (BOX.h + 24) + 6;
    lanes.push({ bank, y, height }); y += height;
  }
  const detail = h("p", { class: "mapnote", "aria-live": "polite" }, "Choose an account to see what it received and where it went.");
  const svg = s("svg", { viewBox: `0 0 ${W} ${y}`, class: "map", role: "group", "aria-label": "Money map, one lane per bank" });
  const defs = s("defs", {}, s("marker", { id: "tip", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto" }, s("path", { d: "M0 0L10 5L0 10z" })));
  svg.append(defs, ...lanes.map((l, i) => s("g", {}, s("rect", { x: 0, y: l.y, width: W, height: l.height, class: i % 2 ? "lane odd" : "lane" }), s("text", { x: 16, y: l.y + 32, class: "lanename" }, l.bank, s("title", {}, BANKS[l.bank])))));
  const labels = [], drawn = [];
  for (const e of edges) {
    const a = pos[e.a], b = pos[e.b]; if (!a || !b) continue;
    const x1 = a.x + BOX.w, y1 = a.y + BOX.h / 2, x2 = b.x, y2 = b.y + BOX.h / 2, bend = Math.max((x2 - x1) / 2, 30);
    const path = a === b ? `M${x1 - 40} ${a.y} c 0 -22 36 -22 36 0` : x2 > x1 ? `M${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2 - 2} ${y2}` : `M${a.x + BOX.w / 2} ${a.y + BOX.h} L ${b.x + BOX.w / 2} ${b.y}`;
    const line = s("path", { d: path, class: "flow", "marker-end": "url(#tip)" }, s("title", {}, `${e.ref || "Transfer"}: ${taka(e.amount)} from ${e.from} to ${e.to}`));
    drawn.push({ e, line }); svg.append(line);
    // the label sits three quarters along, where lines that start together have already parted
    const t = 0.7, q = 1 - t, at = (p0, p1, p2, p3) => q ** 3 * p0 + 3 * q * q * t * p1 + 3 * q * t * t * p2 + t ** 3 * p3;
    if (a !== b) labels.push(s("text", { x: x2 > x1 ? at(x1, x1 + bend, x2 - bend, x2) : (a.x + b.x) / 2 + BOX.w / 2, y: (x2 > x1 ? at(y1, y1, y2, y2) : (y1 + y2) / 2) + (y2 < y1 ? 16 : -6), class: "amount" }, count(e.amount)));
  }
  const groups = [];
  const show = n => {
    groups.forEach(([g, m]) => g.setAttribute("aria-pressed", m === n));
    drawn.forEach(({ e, line }) => line.classList.toggle("on", e.a === n.key || e.b === n.key));
    const sent = edges.filter(e => e.a === n.key && e.to !== "CASH").reduce((t, e) => t + e.amount, 0);
    detail.textContent = `${n.account} at ${BANKS[n.bank]}${n.several > 1 ? ` (${n.several} accounts, ids hidden)` : ""}: ` + (n.victim ? `${taka(sent)} left this account.`
      : n.untraced ? "money reached it, but the trace did not go further."
      : `received ${taka(n.received)}` + (n.moved ? `, sent on ${taka(n.moved)}` : "") + (n.cash_out ? `, ${taka(n.cash_out)} taken as cash` : "") + `. Of the traced money ${taka(n.resting)} is still there, ${taka(n.frozen || 0)} under a freeze.`);
  };
  for (const { x, y: top, n } of Object.values(pos)) {
    const [state, text] = nodeState(n, pending);
    const g = s("g", { class: "node " + state, tabindex: 0, role: "button", "aria-pressed": "false", "aria-label": `${n.account}, ${BANKS[n.bank]}, ${text}` },
      s("rect", { x, y: top, width: BOX.w, height: BOX.h, rx: 6 }), s("text", { x: x + 12, y: top + 21, class: "acct" }, n.account), s("text", { x: x + 12, y: top + 39, class: "what" }, text));
    if (n.cash_out && state !== "cash") g.append(s("text", { x: x + 12, y: top + BOX.h + 15, class: "cashnote" }, `${count(n.cash_out)} taken as cash`));
    g.addEventListener("click", () => show(n));
    g.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(n); } });
    groups.push([g, n]); svg.append(g);
  }
  svg.append(...labels);
  return h("div", { class: "mapbox" }, h("div", { class: "scroll" }, svg), detail);
}
