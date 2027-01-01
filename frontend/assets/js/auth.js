// Signing in, asking for access, waiting for approval. The server decides; these pages only ask it.
import { h, fill, api, session, BANKS } from "./core.js";
import { icon } from "./icons.js";
import { btn, field, moneyBar } from "./ui.js";
import { signOut, logo, skyline } from "./shell.js";

const frame = (...form) => h("div", { class: "door" },
  h("section", { class: "pitch" }, h("div", { class: "brand" }, logo(), h("b", {}, "Golden Hour"), h("span", {}, "Fraud response for the banks of Byte City")), h("div", {}, h("p", { class: "say" }, "Stolen money crosses five banks in minutes. This service follows it and asks each bank to freeze it in time."),
    h("div", { class: "sample" }, moneyBar({ stolen: 130000, frozen: 86000, cash: 14000 }), h("small", {}, "Example: a 130,000 Tk theft while the case is still open"))), h("p", { class: "fine" }, "For bank fraud desks and the service admin. Customers write through their own bank."), skyline()),
  h("main", { class: "form" }, form));

function password(extra = {}) {
  const input = h("input", { type: "password", required: true, autocomplete: "current-password", ...extra });
  const eye = h("button", { type: "button", class: "iconbtn", "aria-label": "Show password", "aria-pressed": "false", onclick: () => { const on = input.type === "password"; input.type = on ? "text" : "password"; eye.setAttribute("aria-pressed", on); fill(eye, icon(on ? "eye-off" : "eye")); } }, icon("eye"));
  return [input, h("span", { class: "withbtn" }, input, eye)];
}
function form(title, intro, fields, action, submit, ...after) {
  const err = h("p", { class: "err", role: "alert" }), go = h("button", { class: "btn primary big" }, action);
  return h("form", { onsubmit: async e => { e.preventDefault(); err.textContent = ""; go.disabled = true; try { await submit(); } catch (x) { err.textContent = x.message; } go.disabled = false; } }, h("h1", {}, title), h("p", { class: "soft" }, intro), fields, err, go, after);
}
const home = user => (user.role === "admin" ? "#/admin" : user.status === "APPROVED" ? "#/portal" : "#/pending");

export function loginPage(app, kind, startDemo) {
  const admin = kind === "admin", email = h("input", { type: "email", required: true, autocomplete: "username" }), [pw, pwBox] = password(), keep = h("input", { type: "checkbox" });
  const view = form(admin ? "Admin sign-in" : "Bank officer sign-in", admin ? "For the team that runs the service." : "You see only the cases that involve your bank.",
    [field("Email", email), field("Password", pwBox), h("label", { class: "check" }, keep, "Remember me on this computer")], "Sign in", async () => {
      const r = await api("/auth/login", { method: "POST", body: { email: email.value, password: pw.value } });
      session.set(r.token, r.user, { remember: keep.checked }); location.hash = home(r.user);
    }, admin ? null : h("p", { class: "row" }, "New at the fraud desk?", h("a", { class: "btn small", href: "#/register" }, icon("users", 15), "Register / Ask for access")));
  const demoError = h("p", { class: "err", role: "alert" }), demo = key => startDemo(key).catch(e => { demoError.textContent = e.message; });
  fill(app, frame(h("nav", { class: "seg", "aria-label": "Who is signing in" }, h("a", { href: "#/login", "aria-current": admin ? null : "page" }, "Bank officer"), h("a", { href: "#/login/admin", "aria-current": admin ? "page" : null }, "Admin")), view,
    // sign-in is the way to the real records; the fictional demo stays reachable, but cannot be mistaken for them
    h("div", { class: "trydemo" }, h("p", {}, "No account? The same screens with fictional demo data, not the records of any run: ", h("button", { type: "button", class: "linkish", onclick: () => demo("admin") }, "admin demo"), ", ",
      h("button", { type: "button", class: "linkish", onclick: () => demo("NEON") }, "bank demo"), "."), demoError)));
  email.focus();
}

export function registerPage(app) {
  const name = h("input", { required: true, maxlength: 80, autocomplete: "name" }), bank = h("select", { required: true }, h("option", { value: "" }, "Choose your bank"), Object.entries(BANKS).map(([k, v]) => h("option", { value: k }, `${v} (${k})`)));
  const email = h("input", { type: "email", required: true, autocomplete: "email" }), [pw, pwBox] = password({ autocomplete: "new-password", minlength: 8 });
  fill(app, frame(form("Ask for access", "The service admin approves every officer before the portal opens.",
    [field("Your name", name), field("Bank", bank), field("Official email", email), field("Password", pwBox, "At least 8 characters.")], "Send request", async () => {
      await api("/auth/signup", { method: "POST", body: { name: name.value, bank_id: bank.value, email: email.value, password: pw.value } });
      sessionStorage.setItem("gh_waiting", JSON.stringify({ email: email.value, bank: bank.value })); location.hash = "#/pending";
    }, h("p", {}, "Already approved? ", h("a", { href: "#/login" }, "Sign in")))));
  name.focus();
}

export function pendingPage(app) {
  const u = session.user, asked = JSON.parse(sessionStorage.getItem("gh_waiting") || "null"), bank = BANKS[u?.bank_id || asked?.bank] || "your bank", email = u?.email || asked?.email;
  const stopped = u?.status === "SUSPENDED", out = h("p", { role: "status" });
  const check = btn("Check again", async () => {
    try { const { user } = await api("/me"); session.user.status = user.status; if (user.status === "APPROVED") { const keep = !!localStorage.getItem("gh_token"); session.set(session.token, user, { remember: keep }); location.hash = "#/portal"; } else out.textContent = stopped ? "Still suspended." : "Not approved yet."; } catch (e) { out.textContent = e.message; }
  }, { kind: "primary" });
  fill(app, frame(h("div", { class: "waiting" }, icon(stopped ? "circle-alert" : "hourglass", 32), h("h1", {}, stopped ? "Your access is suspended" : "Waiting for approval"),
    h("p", {}, stopped ? `The service admin has suspended this account at ${bank}. Contact the admin to have it opened again.` : `Your request for ${bank} has been sent. The service admin must approve it before you can see any case.`), email ? h("p", { class: "soft" }, `Account: ${email}`) : null,
    h("p", { class: "soft" }, "Your bank's cases are still handled while you wait."), h("div", { class: "row" }, u ? check : h("a", { class: "btn primary", href: "#/login" }, "Go to sign-in"), u ? btn("Sign out", signOut) : null), out)));
}
