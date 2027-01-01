// Golden Hour front end: the router. Plain ES modules, no build step; the backend serves these files as they are.
import { h, api, session, isAdmin, Page, bestRun } from "./core.js";
import { icon } from "./icons.js";
import { shell } from "./shell.js";
import { loginPage, registerPage, pendingPage } from "./auth.js";
import { caseView } from "./caseview.js";
import { casesPage } from "./cases.js";
import { messagesPage } from "./messages.js";
import * as admin from "./admin.js";
import * as portal from "./portal.js";

const app = document.getElementById("app");
const ADMIN = { "": admin.overview, banks: admin.banks, cases: casesPage, messages: messagesPage, activity: admin.activity, cost: admin.cost, settings: admin.city, account: admin.account };
const PORTAL = { "": portal.overview, cases: casesPage, messages: messagesPage, freezes: portal.freezes, notices: portal.notices, documents: portal.documents, corrections: portal.corrections, settings: portal.settings };
const states = {};   // filters and sorting per page, kept while the tab is open
let page = null, last = "", picking = null;   // picking: the first look at the runs after a sign-in, to open on the live or newest one

async function startDemo(key) {
  const { demoUser } = await import("./demo.js");
  session.set("demo", await demoUser(key), { demo: true });
  for (const k in states) delete states[k];
  const to = key === "admin" ? "#/admin" : "#/portal";
  if (location.hash === to) route(); else location.hash = to;
}

const stop = (title, text, href, label) => h("div", { class: "state full" }, icon("lock", 28), h("h1", {}, title), h("p", {}, text), h("a", { class: "btn primary", href }, label));

function route() {
  page?.leave(); document.querySelectorAll("dialog").forEach(d => d.remove());
  page = new Page(document.createElement("div"));
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const [area = "", name = "", ...rest] = path.split("/").map(x => { try { return decodeURIComponent(x); } catch { return x; } });
  document.title = "Golden Hour";
  if (area === "register") return registerPage(app);
  if (area === "pending") return pendingPage(app);
  if (!session.token || !session.user || area === "login") return loginPage(app, name, startDemo);
  const mine = isAdmin() ? "admin" : "portal";
  if (!isAdmin() && session.user.status !== "APPROVED") return pendingPage(app);
  if (!session.runPicked) return void (app.replaceChildren(h("main", {}, h("div", { class: "loading", role: "status" }, h("span", { class: "sr" }, "Loading"), h("i"), h("i"), h("i")))), picking ||= api("/runs").catch(() => []).then(list => { picking = null; session.setRun(bestRun(list)?.run_key || ""); route(); }));
  const home = "#/" + mine, pages = isAdmin() ? ADMIN : PORTAL, view = pages[name], wrong = area && area !== mine;
  page.root = shell(page, app, wrong || !view ? "" : home + (name ? "/" + name : ""), route, startDemo);
  if (last !== location.hash) scrollTo(0, 0);
  last = location.hash;
  if (wrong && (area === "admin" || area === "portal")) page.root.append(stop("You cannot open this page", isAdmin() ? "The bank portal is for bank officers. You are signed in as the service admin." : "The admin portal is for the team that runs the service. You are signed in as a bank officer.", home, "Go to overview"));
  else if (wrong || !view) page.root.append(stop("This page does not exist", "The address may be old or mistyped.", home, "Go to overview"));
  else if (name === "cases" && rest.length >= 2) caseView(page, rest[0], rest[1]);
  else {
    const state = states[mine + name] ||= {};
    // a link such as #/admin/cases?status=Recovered sets that page's filters once; the address is then cleaned
    if (query) { for (const k of ["q", "date", "priority", "status", "kind", "bank", "outcome", "tab"]) delete state[k]; Object.assign(state, Object.fromEntries(new URLSearchParams(query)), { page: 0 }); history.replaceState(null, "", "#/" + path); last = location.hash; }
    view(page, state);
  }
  document.title = `${page.root.querySelector("h1")?.firstChild?.textContent || (rest[1] ? `Case ${rest[1]}` : "Golden Hour")} | Golden Hour`;
}
window.addEventListener("hashchange", route);
route();
