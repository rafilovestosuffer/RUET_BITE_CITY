// Two small charts: bars per hour and ranked bars. Both print their numbers, so nothing depends on hovering or colour.
import { h, count } from "./core.js";

/** Cases opened per city hour, split in two: still open and closed. */
export function hourChart(cases) {
  if (!cases.length) return h("p", { class: "soft pad" }, "No cases in this run yet.");
  const at = c => Number(c.opened_at.slice(11, 13)), hours = cases.map(at), first = Math.min(...hours), last = Math.max(...hours, first + 3);
  const slots = Array.from({ length: last - first + 1 }, (_, i) => { const mine = cases.filter(c => at(c) === first + i); return { hour: first + i, open: mine.filter(c => c.status === "OPEN").length, all: mine.length }; });
  const top = Math.max(...slots.map(s => s.all));
  return h("figure", { class: "hours" },
    h("div", { class: "cols", role: "img", "aria-label": "Cases opened per hour: " + slots.map(s => `${s.hour}:00, ${s.all}`).join("; ") },
      slots.map(s => h("div", { class: "col", title: `${s.hour}:00 to ${s.hour + 1}:00: ${s.all} opened, ${s.open} still open` }, h("b", {}, s.all || ""),
        h("i", { class: "open", style: `height:${(s.open / top) * 110}px` }), h("i", { class: "done", style: `height:${((s.all - s.open) / top) * 110}px` }), h("span", {}, `${String(s.hour).padStart(2, "0")}:00`)))),
    h("figcaption", { class: "key" }, h("span", {}, h("i", { class: "k-open" }), "Still open"), h("span", {}, h("i", { class: "k-done" }), "Closed"), h("span", { class: "soft" }, "City time")));
}

/** rows: [label, value, tone?, href?] */
export function rankBars(rows, format = count, none = "Nothing to show yet.") {
  const top = Math.max(...rows.map(r => r[1]), 0);
  if (!top) return h("p", { class: "soft pad" }, none);
  return h("ul", { class: "ranks" }, rows.map(([label, value, tone, href]) => h("li", {}, href ? h("a", { href }, label) : h("span", {}, label),
    h("i", { class: "track" }, h("i", { class: tone || "", style: `width:${(value / top) * 100}%` })), h("b", {}, format(value)))));
}
