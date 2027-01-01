// Small charts drawn from the same rows the tables show. Each prints its numbers, so nothing depends on hovering or on colour.
import { h, count } from "./core.js";

const hourOf = iso => Number(String(iso).slice(11, 13));
/** How many of `times` fall into each city hour, from the first hour seen to the last. */
export function perHour(times) {
  const hours = times.filter(Boolean).map(hourOf).filter(Number.isFinite); if (!hours.length) return [];
  const first = Math.min(...hours), last = Math.max(...hours);
  return Array.from({ length: last - first + 1 }, (_, i) => hours.filter(x => x === first + i).length);
}
/** The little bars in a key figure: real counts, oldest first. The same numbers stand in the chart or table below. */
export function spark(values, what = "per city hour") {
  const top = Math.max(...values, 0);
  return values.length > 1 && top ? h("span", { class: "spark", title: `${what}: ${values.join(", ")}`, "aria-hidden": "true" }, values.slice(-12).map(v => h("i", { style: `height:${Math.max((v / top) * 100, 6)}%` }))) : null;
}

/** A round number at or above `n`, so the axis ends on something readable. */
const ceil = n => { if (n <= 4) return 4; const p = 10 ** Math.floor(Math.log10(n)); return [1, 2, 4, 5, 10].map(k => k * p).find(v => v >= n); };
/** Stacked or grouped columns. groups: [label, title, [[class, value], ...]] */
function columns(groups, { stacked, label }) {
  const top = ceil(Math.max(...groups.map(([, , v]) => stacked ? v.reduce((t, [, n]) => t + n, 0) : Math.max(...v.map(x => x[1])))));
  return h("div", { class: "plot" + (stacked ? " stacked" : ""), role: "img", "aria-label": label },
    h("div", { class: "grid", "aria-hidden": "true" }, [1, .5, 0].map(k => h("span", { "data-n": count(top * k) }))),
    h("div", { class: "cols" }, groups.map(([name, title, values]) => { const all = values.reduce((t, [, n]) => t + n, 0);
      return h("div", { class: "col", title }, h("div", { class: "bars" }, values.map(([k, n]) => n ? h("i", { class: k, style: `height:${(n / top) * 100}%` }, !stacked || values.filter(v => v[1]).at(0)[0] === k ? h("b", {}, stacked ? all : n) : null) : stacked ? null : h("i", { class: "nil" }))), h("span", {}, name)); })));
}
const key = (...items) => h("figcaption", { class: "key" }, items.map(([k, t]) => h("span", { class: k ? "" : "soft" }, k ? h("i", { class: "k-" + k }) : null, t)));

/** Cases opened per city hour, split in two: still open and closed. */
export function hourChart(cases) {
  if (!cases.length) return h("p", { class: "soft pad" }, "No cases in this run yet.");
  const hours = cases.map(c => hourOf(c.opened_at)), first = Math.min(...hours), last = Math.max(...hours, first + 3);
  const slots = Array.from({ length: last - first + 1 }, (_, i) => { const mine = cases.filter(c => hourOf(c.opened_at) === first + i); return { hour: first + i, open: mine.filter(c => c.status === "OPEN").length, all: mine.length }; });
  return h("figure", { class: "chart" }, columns(slots.map(s => [`${String(s.hour % 24).padStart(2, "0")}:00`, `${s.hour}:00 to ${s.hour + 1}:00: ${s.all} opened, ${s.open} still open`, [["open", s.open], ["done", s.all - s.open]]]),
    { stacked: true, label: "Cases opened per hour: " + slots.map(s => `${s.hour}:00, ${s.all}`).join("; ") }), key(["open", "Still open"], ["done", "Closed"], ["", "City time"]));
}

/** Open and closed cases side by side for every bank. rows: [code, name, open, closed] */
export function bankChart(rows) {
  if (!rows.some(r => r[2] + r[3])) return h("p", { class: "soft pad" }, "No cases in this run yet.");
  return h("figure", { class: "chart" }, columns(rows.map(([code, name, open, closed]) => [code, `${name}: ${open} open, ${closed} closed`, [["done", closed], ["open", open]]]),
    { label: "Cases by bank: " + rows.map(([, name, open, closed]) => `${name}, ${open} open, ${closed} closed`).join("; ") }), key(["done", "Closed"], ["open", "Open"], ["", "A case that crosses banks counts at each"]));
}

/** A ring of a few groups with the exact parts listed beside it. groups: [label, class, [[part, n, href], ...]] */
export function ring(groups, what) {
  const sum = g => g[2].reduce((t, p) => t + p[1], 0), all = groups.reduce((t, g) => t + sum(g), 0);
  if (!all) return h("p", { class: "soft pad" }, "No cases in this run yet.");
  const NS = "http://www.w3.org/2000/svg", R = 52, C = 2 * Math.PI * R, shown = groups.filter(sum), gap = shown.length > 1 ? 3 : 0;
  const svg = document.createElementNS(NS, "svg"); svg.setAttribute("viewBox", "0 0 128 128"); svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${all} ${what}: ` + shown.map(g => `${g[0]} ${sum(g)}`).join(", "));
  let at = 0;
  for (const g of shown) {
    const len = (sum(g) / all) * C, arc = document.createElementNS(NS, "circle"), title = document.createElementNS(NS, "title");
    for (const [k, v] of Object.entries({ cx: 64, cy: 64, r: R, class: "arc " + g[1], "stroke-dasharray": `${Math.max(len - gap, 1)} ${C}`, "stroke-dashoffset": -at, transform: "rotate(-90 64 64)" })) arc.setAttribute(k, v);
    title.textContent = `${g[0]}: ${sum(g)} of ${all}`; arc.append(title); svg.append(arc); at += len;
  }
  return h("div", { class: "ring" }, h("div", { class: "ring-plot" }, svg, h("div", { class: "ring-mid" }, h("b", {}, count(all)), h("span", {}, what))),
    h("ul", { class: "ring-key" }, shown.map(g => h("li", {}, h("i", { class: "k-" + g[1] }), h("span", {}, h("b", {}, g[0]), h("small", {}, g[2].filter(p => p[1]).map(([t, n, href], i) => [i ? ", " : "", href ? h("a", { href }, g[2].filter(p => p[1]).length > 1 ? `${t} ${n}` : "Show these") : `${t} ${n}`]))),
      h("span", { class: "ring-n" }, h("b", {}, count(sum(g))), h("small", {}, `${Math.round((sum(g) / all) * 100)}%`))))));
}

/** rows: [label, value, tone?, href?] */
export function rankBars(rows, format = count, none = "Nothing to show yet.") {
  const top = Math.max(...rows.map(r => r[1]), 0);
  if (!top) return h("p", { class: "soft pad" }, none);
  return h("ul", { class: "ranks" }, rows.map(([label, value, tone, href]) => h("li", {}, href ? h("a", { href }, label) : h("span", {}, label), h("b", {}, format(value)),
    h("i", { class: "track" }, h("i", { class: tone || "", style: `width:${(value / top) * 100}%` })))));
}
