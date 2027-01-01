// Golden Hour front end: sign-in, the admin panel and the bank portal. Plain ES modules, no build step.
import { h, api, session, taka, usd, clock, ago, runQuery, chip, bankChips, outcomeChip, table, num } from "./ui.js";
import { caseView } from "./caseview.js";

const app = document.getElementById("app");
const BANKS = { BCB: "Byte City Bank", DOEL: "Doel Wallet", NEON: "Neon Bank", OHB: "Old Harbour Bank", SKY: "Skyline Bank" };
let stopView = null;
let poll = null;
let liveTimer = null;

function every(ms, fn) { clearInterval(poll); poll = setInterval(() => { if (!document.querySelector("dialog[open]")) fn(); }, ms); }

// ---- sign in / sign up ----------------------------------------------------------------------------
function loginView() {
  let mode = "in";
  const err = h("div", { class: "err" });
  const email = h("input", { type: "email", placeholder: "you@bank.example" }), pw = h("input", { type: "password" });
  const name = h("input", {}), bank = h("select", {}, Object.entries(BANKS).map(([k, v]) => h("option", { value: k }, v)));
  const box = h("div", { class: "panel" });
  async function submit() {
    err.textContent = "";
    try {
      if (mode === "in") {
        const r = await api("/auth/login", { method: "POST", body: { email: email.value, password: pw.value } });
        session.set(r.token, r.user); location.hash = r.user.role === "admin" ? "#/admin" : "#/portal"; route();
      } else {
        await api("/auth/signup", { method: "POST", body: { email: email.value, password: pw.value, name: name.value, bank_id: bank.value } });
        mode = "in"; draw(); err.textContent = "Registered. An admin must approve your account before you can sign in to the portal.";
      }
    } catch (e) { err.textContent = e.message; }
  }
  function draw() {
    box.replaceChildren(
      h("div", { class: "tabs" }, h("button", { class: mode === "in" ? "on" : "", onclick: () => { mode = "in"; draw(); } }, "Sign in"),
        h("button", { class: mode === "up" ? "on" : "", onclick: () => { mode = "up"; draw(); } }, "Bank officer sign-up")),
      mode === "up" ? h("label", {}, "Your name", name) : null, mode === "up" ? h("label", {}, "Your bank", bank) : null,
      h("label", {}, "Email", email), h("label", {}, "Password", pw), err,
      h("button", { class: "primary", onclick: submit }, mode === "in" ? "Sign in" : "Request access"),
      mode === "up" ? h("div", { class: "soft small" }, "New officers wait for approval by the service admin. Customers never sign in here: they write through their own bank.") : null);
  }
  draw();
  pw.addEventListener("keydown", e => e.key === "Enter" && submit());
  app.replaceChildren(h("div", { class: "login" }, h("h1", {}, "Golden Hour"), h("p", { class: "soft" }, "One service that follows stolen money across the banks of Byte City."), box));
}

// ---- shell ------------------------------------------------------------------------------------------
async function shell(links, active, title, subtitle) {
  const runs = await api("/runs").catch(() => []);
  if (!session.run && runs.length) session.run = "";
  const pick = h("select", { onchange: e => { session.run = e.target.value; localStorage.setItem("gh_run", session.run); route(); } },
    h("option", { value: "" }, "All runs"), runs.map(r => h("option", { value: r.run_key, selected: r.run_key === session.run },
      `${r.run_id} \u00b7 ${r.status.toLowerCase()} \u00b7 ${r.starts_at ? clock(r.starts_at) : "connecting"} \u00b7 first seen ${ago(r.first_seen)}`)));
  const content = h("div", {});
  const liveBox = h("span", { class: "row" });
  const drawLive = list => liveBox.replaceChildren(...list.filter(r => r.status === "RUNNING" || r.status === "JOINING").map(r => {
    if (r.status === "JOINING") return chip(`${r.run_id} connecting banks`, "warn");
    const left = Number(r.minutes_left);
    return chip(`${r.run_id} live \u00b7 city time ${r.city_now ? clock(r.city_now) : "\u2026"} \u00b7 ${Number.isFinite(left) ? Math.max(0, Math.round(left)) + " city min left" : "time left unknown"}`, "good");
  }));
  drawLive(runs);
  clearInterval(liveTimer);
  liveTimer = setInterval(async () => { if (!document.body.contains(liveBox)) return clearInterval(liveTimer); drawLive(await api("/runs").catch(() => [])); }, 5000);
  app.replaceChildren(h("div", { class: "shell" },
    h("div", { class: "side" }, h("div", { class: "logo" }, "Golden Hour"),
      h("div", { class: "sub" }, session.user.role === "admin" ? "Admin panel" : (BANKS[session.user.bank_id] || "") + " portal"),
      links.map(([href, text]) => h("a", { href, class: href === active ? "on" : "" }, text)),
      h("div", { class: "who" }, session.user.email, h("br"), h("a", { style: "padding:0;color:#fff", onclick: () => { session.clear(); location.hash = "#/login"; route(); } }, "Sign out"))),
    h("div", { class: "main" }, h("div", { class: "top" }, h("div", {}, h("h1", {}, title), h("div", { class: "soft" }, subtitle || "")),
      h("div", { class: "runpick" }, liveBox, "Run", pick)), content)));
  return content;
}

const ADMIN_LINKS = [["#/admin", "Overview"], ["#/admin/banks", "Banks and officers"], ["#/admin/cases", "All cases"], ["#/admin/activity", "Activity and failures"], ["#/admin/cost", "LLM cost"], ["#/admin/settings", "City connection"]];
const PORTAL_LINKS = [["#/portal", "Worklist"], ["#/portal/freezes", "Freezes at my bank"], ["#/portal/notices", "Notices"], ["#/portal/documents", "Bank documents"], ["#/portal/corrections", "Corrections"]];

function worklist(rows, open) {
  return table(["Case", "", "Banks", { t: "At risk", cls: "num" }, { t: "Stolen", cls: "num" }, { t: "Frozen", cls: "num" }, "Latest step and top reason", { t: "Cost", cls: "num" }],
    rows.map(c => ({ data: c, cells: [
      h("div", {}, h("b", {}, c.case_id), " ", h("span", { class: "soft small" }, c.run_key.split(":")[1]), h("div", { class: "soft small" }, clock(c.opened_at) + " \u00b7 " + c.kind.toLowerCase())),
      h("div", {}, outcomeChip(c), c.urgent ? chip("urgent", "bad") : null, c.unsure ? chip("unsure", "warn") : null, c.temporary ? chip("temporary freeze " + taka(c.temporary), "warn") : null,
        (c.linked || []).length ? chip("linked " + c.linked.join(", ")) : null),
      bankChips(c.banks), num(c.at_risk ? taka(c.at_risk) : "-"), num(taka(c.stolen)), num(taka(c.frozen)),
      h("div", {}, h("div", {}, c.last_step || ""), h("div", { class: "soft small" }, c.top_reason || "")), num(usd(c.cost))] })), open);
}

// ---- admin ------------------------------------------------------------------------------------------
async function adminOverview() {
  const root = await shell(ADMIN_LINKS, "#/admin", "Overview", "Everything the service is doing, across all banks.");
  async function load() {
    const o = await api("/admin/overview" + runQuery());
    root.replaceChildren(
      h("div", { class: "grid g5" },
        h("div", { class: "stat" }, h("b", {}, o.totals.cases), h("span", {}, `cases (${o.totals.open || 0} open)`)),
        h("div", { class: "stat" }, h("b", {}, taka(o.totals.stolen)), h("span", {}, "reported stolen")),
        h("div", { class: "stat" }, h("b", {}, taka(o.totals.frozen)), h("span", {}, "frozen")),
        h("div", { class: "stat" }, h("b", {}, usd(o.llm.cost)), h("span", {}, `LLM cost, ${o.llm.calls} calls`)),
        h("div", { class: "stat" }, h("b", {}, `${o.events.c || 0}`), h("span", {}, `events (${o.events.waiting || 0} waiting, ${o.events.errors || 0} failed)`))),
      h("div", { style: "height:14px" }),
      h("div", { class: "panel" }, h("h2", {}, "Banks"),
        table(["Bank", "Portal", "Officers", { t: "Cases", cls: "num" }, { t: "Open", cls: "num" }, { t: "Failures", cls: "num" }, ""],
          o.banks.map(b => ({ cells: [h("b", {}, `${b.name} (${b.bank_id})`), chip(b.status.toLowerCase(), b.status === "ACTIVE" ? "good" : "bad"),
            Object.entries(b.officers).map(([s, n]) => chip(`${n} ${s.toLowerCase()}`, s === "PENDING" ? "warn" : "")), num(b.cases), num(b.open), num(b.failures),
            h("button", { class: "mini" + (b.status === "ACTIVE" ? " danger" : ""), onclick: async () => { await api(`/admin/banks/${b.bank_id}/${b.status === "ACTIVE" ? "suspend" : "activate"}`, { method: "POST" }); load(); } },
              b.status === "ACTIVE" ? "Suspend portal" : "Reopen portal")] }))),
        h("div", { class: "soft small", style: "margin-top:8px" }, "Suspending a bank closes its portal only. The AI keeps handling every case of that bank; no case waits for a click.")),
      h("div", { class: "panel" }, h("h2", {}, "City connection"), h("div", { class: "kv" }, h("span", {}, "City address"), h("span", { class: "mono" }, o.city.url), h("span", {}, "Key"), h("span", {}, o.city.key_set ? "set" : "missing"))));
  }
  await load(); every(4000, load);
}

async function adminBanks() {
  const root = await shell(ADMIN_LINKS, "#/admin/banks", "Banks and officers", "Approve or suspend the people who may open a bank's portal.");
  async function load() {
    const users = await api("/admin/users");
    root.replaceChildren(h("div", { class: "panel" }, table(["Officer", "Bank", "Status", "Registered", ""],
      users.filter(u => u.role === "officer").map(u => ({ cells: [h("div", {}, h("b", {}, u.name), h("div", { class: "soft small" }, u.email)), chip(u.bank_id, "brand"),
        chip(u.status.toLowerCase(), u.status === "APPROVED" ? "good" : u.status === "PENDING" ? "warn" : "bad"), ago(u.created),
        h("div", { class: "row" }, u.status !== "APPROVED" ? h("button", { class: "mini primary", onclick: async () => { await api(`/admin/users/${u.id}/approve`, { method: "POST" }); load(); } }, "Approve") : null,
          u.status !== "SUSPENDED" ? h("button", { class: "mini danger", onclick: async () => { await api(`/admin/users/${u.id}/suspend`, { method: "POST" }); load(); } }, "Suspend") : null)] })))));
  }
  await load(); every(6000, load);
}

async function adminCases(runKey, caseId) {
  const root = await shell(ADMIN_LINKS, "#/admin/cases", "All cases", "Every case of every bank. Open one to follow it step by step.");
  if (caseId) { stopView = await caseView(root, runKey, caseId, () => { location.hash = "#/admin/cases"; }); return; }
  async function load() { root.replaceChildren(h("div", { class: "panel" }, worklist(await api("/admin/cases" + runQuery()), c => { location.hash = `#/admin/cases/${encodeURIComponent(c.run_key)}/${c.case_id}`; }))); }
  await load(); every(4000, load);
}

async function adminActivity() {
  const root = await shell(ADMIN_LINKS, "#/admin/activity", "Activity and failures", "The live record across all banks, and everything that went wrong.");
  async function load() {
    const a = await api("/admin/activity" + runQuery());
    root.replaceChildren(h("div", { class: "split" },
      h("div", { class: "panel" }, h("h2", {}, "Latest steps"), table(["Time", "Case", "Step", "Result", "Banks"],
        a.steps.map(s => ({ cells: [clock(s.at_city), s.case_id || s.message_id || "-", s.step, h("span", { class: "soft" }, (s.result || "").slice(0, 110)), bankChips(s.banks)] })))),
      h("div", { class: "panel" }, h("h2", {}, "What failed"), table(["When", "Case", "Bank", "What", "Detail"],
        a.failures.map(f => ({ cells: [ago(f.at), f.case_id || "-", f.bank || "-", f.what, h("span", { class: "soft small" }, f.detail)] }))))));
  }
  await load(); every(4000, load);
}

async function adminCost() {
  const root = await shell(ADMIN_LINKS, "#/admin/cost", "LLM cost", "The LLM only reads messages, scans and documents. Rules, tracing and decisions cost nothing.");
  const c = await api("/admin/costs" + runQuery());
  root.replaceChildren(
    h("div", { class: "grid g3" }, h("div", { class: "stat" }, h("b", {}, usd(c.total.cost)), h("span", {}, "total estimated cost")),
      h("div", { class: "stat" }, h("b", {}, c.total.calls), h("span", {}, "LLM calls")), h("div", { class: "stat" }, h("b", {}, usd(c.per_case_average)), h("span", {}, "average per case"))),
    h("div", { style: "height:14px" }),
    h("div", { class: "split" },
      h("div", { class: "panel" }, h("h2", {}, "Per case or message"), table(["Run", "Case / message", { t: "Calls", cls: "num" }, { t: "Tokens in", cls: "num" }, { t: "Tokens out", cls: "num" }, { t: "Cost", cls: "num" }],
        c.by_case.map(r => ({ cells: [h("span", { class: "soft small" }, r.run_key || "library"), r.what, num(r.calls), num(r.tokens_in), num(r.tokens_out), num(usd(r.cost))] })))),
      h("div", { class: "panel" }, h("h2", {}, "By purpose and model"), table(["Purpose", "Model", { t: "Calls", cls: "num" }, { t: "Failed", cls: "num" }, { t: "Avg ms", cls: "num" }, { t: "Cost", cls: "num" }],
        c.by_purpose.map(r => ({ cells: [r.purpose, h("span", { class: "soft small" }, r.model), num(r.calls), num(r.failed || 0), num(r.avg_ms), num(usd(r.cost))] }))))));
}

async function adminSettings() {
  const root = await shell(ADMIN_LINKS, "#/admin/settings", "City connection", "Switch between the Test Runner and the Evaluator without a new deployment.");
  const c = await api("/admin/city");
  const url = h("input", { value: c.url }), key = h("input", { type: "password", placeholder: c.key_set ? "key is set (" + c.key_hint + "); type a new one to replace it" : "paste CITY_KEY" });
  const out = h("div", { class: "small" });
  root.replaceChildren(h("div", { class: "panel", style: "max-width:640px;display:grid;gap:12px" },
    h("label", {}, "CITY_URL", url), h("label", {}, "CITY_KEY", key),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => { await api("/admin/city", { method: "POST", body: { url: url.value, key: key.value } }); out.textContent = "Saved."; } }, "Save"),
      h("button", { onclick: async () => { out.textContent = "Checking..."; const r = await api("/admin/city/check", { method: "POST" }); out.replaceChildren(r.ok ? chip(`connected: ${r.documents} bank documents readable`, "good") : chip(`not connected: ${r.error} ${r.message || ""}`, "bad")); } }, "Check connection")), out),
    h("div", { class: "panel", style: "max-width:640px" }, h("h2", {}, "Restart the backend"),
      h("p", { class: "soft small" }, "Stops the process; the host starts it again. On start it resumes unfinished work and fetches every missed event from the city, and no action is sent twice."),
      h("button", { class: "danger", onclick: async e => { if (!confirm("Restart the backend now?")) return; e.target.disabled = true; await api("/admin/restart", { method: "POST" }).catch(() => {}); e.target.textContent = "Restarting..."; setTimeout(() => location.reload(), 6000); } }, "Restart backend")));
}

// ---- bank portal --------------------------------------------------------------------------------------
async function portalCases(runKey, caseId) {
  const root = await shell(PORTAL_LINKS, "#/portal", "Worklist", "Cases that involve your bank. Urgent and unsure ones come first.");
  if (caseId) { stopView = await caseView(root, runKey, caseId, () => { location.hash = "#/portal"; }); return; }
  async function load() {
    try { root.replaceChildren(h("div", { class: "panel" }, worklist(await api("/portal/cases" + runQuery()), c => { location.hash = `#/portal/cases/${encodeURIComponent(c.run_key)}/${c.case_id}`; }))); }
    catch (e) { root.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  }
  await load(); every(4000, load);
}

async function portalFreezes() {
  const root = await shell(PORTAL_LINKS, "#/portal/freezes", "Freezes at my bank", "Every freeze the service asked your bank to place.");
  async function load() {
    try {
      const f = await api("/portal/freezes" + runQuery());
      root.replaceChildren(h("div", { class: "panel" }, table(["Freeze", "Case", "Account", { t: "Amount", cls: "num" }, "Kind", "Status", "Rule", "Since (city time)"],
        f.map(x => ({ data: x, cells: [x.freeze_id, x.case_id, x.account_id, num(taka(x.amount)), chip(x.kind.toLowerCase(), x.kind === "PERMANENT" ? "good" : "warn"),
          chip(x.status.toLowerCase().replace("_", " "), x.status === "ACTIVE" ? "info" : ""), chip(x.basis || "-", "brand mono"), clock(x.updated)] })),
        x => { location.hash = `#/portal/cases/${encodeURIComponent(x.run_key)}/${x.case_id}`; })));
    } catch (e) { root.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  }
  await load(); every(5000, load);
}

async function portalNotices() {
  const root = await shell(PORTAL_LINKS, "#/portal/notices", "Notices", "Short messages your bank writes itself. The AI uses them in its very next answer.");
  const title = h("input", { placeholder: "Title, e.g. Thursday closing time" }), body = h("textarea", { rows: 3, placeholder: "e.g. On Thursday our branches close at 2 PM." });
  let editing = null;
  const list = h("div", {}), err = h("div", { class: "err" });
  async function load() {
    try {
      const items = await api("/portal/notices");
      list.replaceChildren(table(["Notice", "Updated", ""], items.map(n => ({ cells: [h("div", {}, h("b", {}, n.title), h("div", {}, n.body)), ago(n.updated),
        h("div", { class: "row" }, h("button", { class: "mini", onclick: () => { editing = n.id; title.value = n.title; body.value = n.body; save.textContent = "Replace notice"; } }, "Replace"),
          h("button", { class: "mini danger", onclick: async () => { await api("/portal/notices/" + n.id, { method: "DELETE" }); load(); } }, "Remove"))] }))));
    } catch (e) { list.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  }
  const save = h("button", { class: "primary", onclick: async () => {
    err.textContent = "";
    try {
      await api("/portal/notices" + (editing ? "/" + editing : ""), { method: editing ? "PUT" : "POST", body: { title: title.value, body: body.value } });
      editing = null; title.value = ""; body.value = ""; save.textContent = "Add notice"; load();
    } catch (e) { err.textContent = e.message; }
  } }, "Add notice");
  root.replaceChildren(h("div", { class: "note" }, "Notices only help to answer questions. They can never allow a freeze: only the bank documents can."),
    h("div", { class: "panel", style: "display:grid;gap:10px;max-width:720px" }, h("label", {}, "Title", title), h("label", {}, "Text", body), err, h("div", {}, save)),
    h("div", { class: "panel" }, list));
  await load();
}

async function portalDocuments() {
  const root = await shell(PORTAL_LINKS, "#/portal/documents", "Bank documents", "Your bank's manuals, circulars and notices as the service reads them. Read only.");
  try {
    const docs = await api("/portal/documents");
    const viewer = h("dialog", { style: "width:min(760px,94vw)" });
    const read = d => { viewer.replaceChildren(h("h2", {}, `${d.doc_id}: ${d.title}`), h("pre", { class: "text", style: "max-height:60vh;overflow:auto" }, d.text),
      h("div", { style: "height:10px" }), h("button", { onclick: () => viewer.close() }, "Close")); viewer.showModal(); };
    root.replaceChildren(viewer, h("div", { class: "note" }, "Read only. Documents are issued by your bank and the City Banking Office; the service cannot change them. Only fraud documents can allow a freeze; all others are used to answer customer questions."),
      h("div", { class: "panel" }, table(["Document", "Issuer", "Type", "In force from", "Status", "The service uses it for", "What the service understood", ""],
      docs.map(d => ({ cells: [h("div", {}, h("b", { class: "mono" }, d.doc_id), h("div", {}, d.title)), chip(d.issuer, "brand"), chip((d.doc_type || "").toLowerCase()), d.effective,
        chip(d.in_force ? "in force" : "replaced or not yet in force", d.in_force ? "good" : ""), d.used_for.map(u => chip(u, u.startsWith("answering") ? "" : "info")),
        h("span", { class: "soft small" }, d.summary), h("button", { class: "mini", onclick: () => read(d) }, "Read")] })))));
  } catch (e) { root.replaceChildren(h("div", { class: "note warn" }, e.message)); }
}

async function portalCorrections() {
  const root = await shell(PORTAL_LINKS, "#/portal/corrections", "Corrections", "Decisions your officers marked as wrong. The next similar case at your bank uses them.");
  try {
    const c = await api("/portal/corrections");
    root.replaceChildren(h("div", { class: "panel" }, table(["#", "Case", "Decision pattern", "Reason", "Note", "By", "When"],
      c.items.map(x => ({ cells: [x.id, x.case_id, h("span", { class: "mono small" }, x.pattern), chip(x.reason_code.replaceAll("_", " ").toLowerCase(), "warn"), x.note, x.officer, ago(x.at)] })))),
      h("div", { class: "soft small" }, "To add one, open a case and press \u201cMark this decision wrong\u201d on the step."));
  } catch (e) { root.replaceChildren(h("div", { class: "note warn" }, e.message)); }
}

// ---- router -------------------------------------------------------------------------------------------
async function route() {
  clearInterval(poll); if (stopView) { stopView(); stopView = null; }
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  if (!session.token || !session.user || parts[0] === "login") return loginView();
  const admin = session.user.role === "admin";
  try {
    if (admin) {
      if (parts[1] === "banks") return await adminBanks();
      if (parts[1] === "cases") return await adminCases(parts[2], parts[3]);
      if (parts[1] === "activity") return await adminActivity();
      if (parts[1] === "cost") return await adminCost();
      if (parts[1] === "settings") return await adminSettings();
      return await adminOverview();
    }
    if (parts[1] === "cases") return await portalCases(parts[2], parts[3]);
    if (parts[1] === "freezes") return await portalFreezes();
    if (parts[1] === "notices") return await portalNotices();
    if (parts[1] === "documents") return await portalDocuments();
    if (parts[1] === "corrections") return await portalCorrections();
    return await portalCases();
  } catch (e) { app.append(h("div", { class: "note bad", style: "margin:20px" }, e.message)); }
}
window.addEventListener("hashchange", route);
route();
