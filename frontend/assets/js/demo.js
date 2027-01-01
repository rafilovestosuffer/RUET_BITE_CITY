// Demo mode: answers the same API calls from assets/demo/data.json, recorded from the real backend on fictional cases
// (tools/build_demo_data.py). Changes made in the demo stay in this tab's memory and never reach the service.
import { ApiError, session } from "./core.js";

let store = null;
const TIMES = new Set(["first_seen", "created", "updated", "at"]);

function shift(value, by) {
  if (Array.isArray(value)) value.forEach(v => shift(v, by));
  else if (value && typeof value === "object") for (const k in value) { if (TIMES.has(k) && typeof value[k] === "number") value[k] += by; else shift(value[k], by); }
}
async function load() {
  if (store) return store;
  const r = await fetch("/assets/demo/data.json");
  if (!r.ok) throw new ApiError("The demo data could not be loaded.", r.status);
  const data = await r.json();
  shift(data.get, Date.now() / 1000 - data.built_at);
  return (store = data);
}

export async function demoUser(key) { return structuredClone((await load()).users[key]); }

const now = () => Date.now() / 1000;
const stop = (message, status = 400) => { throw new ApiError(message, status); };

export async function demoApi(path, { method, body }) {
  const data = await load(), user = session.user, mine = data.get[user.bank_id || "admin"], admin = data.get.admin;
  const bankOpen = id => admin["/admin/overview"].banks.find(b => b.bank_id === id).status === "ACTIVE";
  if (path.startsWith("/admin") && user.role !== "admin") stop("Only the service admin may do this.", 403);
  if (path.startsWith("/portal")) {
    if (user.role !== "officer") stop("Only bank officers may open the bank portal.", 403);
    if (!bankOpen(user.bank_id)) stop("This bank's portal is suspended. Its cases are still handled by the service.", 403);
  }
  if (method === "GET") {
    const found = mine[decodeURIComponent(path)];
    if (!found) stop(path.includes("/cases/") ? "This case does not involve your bank." : "Not part of the demo.", path.includes("/cases/") ? 403 : 404);
    return structuredClone(found);
  }
  const overviews = Object.entries(admin).filter(([k]) => k.startsWith("/admin/overview")).map(([, v]) => v);
  const [, area, what, id, action] = path.split("/");
  if (area === "admin" && what === "users") {
    const u = admin["/admin/users"].find(x => x.id === Number(id));
    u.status = { approve: "APPROVED", suspend: "SUSPENDED" }[action];
    for (const o of overviews) for (const b of o.banks) {
      b.officers = {};
      admin["/admin/users"].filter(x => x.bank_id === b.bank_id).forEach(x => { b.officers[x.status] = (b.officers[x.status] || 0) + 1; });
    }
    return { ok: true };
  }
  if (area === "admin" && what === "banks") {
    for (const o of overviews) o.banks.find(b => b.bank_id === id).status = action === "suspend" ? "SUSPENDED" : "ACTIVE";
    return { ok: true };
  }
  if (path === "/admin/city/check") return { ok: false, error: "", message: "the demo does not contact the city" };
  if (area === "admin") stop("This changes the running service, so it is switched off in the demo.");
  if (what === "notices") {
    const list = mine["/portal/notices"], at = list.findIndex(n => n.id === Number(id));
    if (method === "DELETE") list.splice(at, 1);
    else if (method === "PUT") Object.assign(list[at], body, { updated: now() });
    else list.unshift({ id: Math.max(0, ...list.map(n => n.id)) + 1, bank: user.bank_id, ...body, updated: now(), created_by: user.email });
    return { ok: true };
  }
  if (what === "corrections") {
    if (body.note.trim().length < 5) stop("Pick a reason code and write a short note.");
    const file = mine[`/portal/cases/${body.run_key}/${body.case_id}`], pattern = file.steps.find(s => s.id === body.step_id).detail.pattern;
    const item = { id: mine["/portal/corrections"].items.length + 1, bank: user.bank_id, ...body, decision: pattern.split("|")[0], pattern, officer: user.email, at: now() };
    mine["/portal/corrections"].items.unshift(item); file.corrections.push(item);
    return { id: item.id, pattern };
  }
  stop("Not part of the demo.", 404);
}
