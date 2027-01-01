# Front end design and API notes

## Product
Golden Hour (Byte City) follows stolen money across five banks and freezes it. The service acts by itself: no case waits for a click. People use these screens to see what it did, why, and under which bank rule.
- Admin: the company that runs the service. Watches all banks, officers, failures, LLM cost.
- Bank officer: a fraud desk at one bank. Sees only cases involving that bank; other banks' details arrive already reduced. Can mark a decision wrong, and write notices.
- Test of success: a judge understands one case in under a minute.

## Direction
A bank operations room: calm, exact, white cards on a light grey page beside a deep green menu. Dense where data is dense.
The one memorable element is the **money position bar**: a full-width bar that splits the stolen amount into frozen, still at risk, and taken as cash. It heads every case, and both overviews open with it in the dark "recovery" slab. The same colours carry into the money map.
The slab says "Live recovery" only while a case is open, and its percentage is rounded down: it never says 100% while some money is missing.

## Colour
The values are the tokens at the top of `frontend/assets/css/app.css`. Primary #00904D. Deep green #233722 (menu, slab). Gold #D5B96B (the open page in the menu). Page #F1F1F1. Card #FFFFFF. Text #182418. Secondary text #526052. Border #E2E6E2.
Success #007A40 on #E6F3EC. Warning #85591A on #FBF3E4. Danger #A63C3C on #FBECEC.
Money: frozen = #00904D, still at risk = #C58A35, taken as cash = #C44F4F, honest receiver = #9AA8A0. Colour always comes with a word.

## Type
Inter for Latin letters and figures, Anek Bangla for Bangla, both served from our own files so the page needs no outside network. Body 14px. Tabular figures in tables and amounts.
Sentence case; the only capitals are the small line above a page title and above the slab's amount.

## Space and shape
Steps of 4: 4, 8, 12, 16, 24, 32, 48. Page padding 32. Radius: panels 18, inner parts 10. Panels are white with a 1px border; only menus and dialogs cast a real shadow.
Key figures are cards with an icon, a value and one line of meaning; tables sit directly in a panel with no inner padding, with their search and filters on top.

## Layout
Sidebar 232px, deep green, icon and label. Top bar 60px: search, run picker, notifications, profile. Content max 1440.
Case page, three depths (5 seconds, 30 seconds, everything): back link with previous and next case; title, status, headline and money position bar; one outcome sentence (why it ended this way, or what happens next); then full width "Decisions, account by account" (decision, how sure, why, rule, evidence, a button to its step) and the money map; then the tabs (timeline with kinds to choose, evidence, messages, audit) beside a 360px side column (proven and claimed, doubts with their account, freezes and their real status, what the caller was told).
Both panels open on the live run, else the newest one; "All runs" is the last choice in the run picker. Overviews start with what is open, then "Worth a review" (closed cases that were not a full recovery, refused, linked or unsure), because a reviewer comes after the run.

## Components
Buttons: primary green fill, secondary white with border, danger white with red text. Height 36, 30 in tables. Focus ring 2px #286B52 offset 2px.
Badges: tint, word, and a small icon for risk. Freeze status words: requested, waiting for approval, temporary, permanent, released, rejected. A request is never drawn as a freeze: dashed outline until the bank confirms.
Timeline marks the source of each step: bank record, bank answer, read by AI, decided by rule.
Icons: Lucide, 1.75 stroke, 16 to 18px, only where they carry meaning.

## Motion
Only in answer to an action: menus, dialogs, toasts, 140ms. Respect reduced motion.

## Code
Plain ES modules in `frontend/assets/js`, no build step, served by the backend. `core.js` session, API, refresh; `ui.js` components; `shell.js` frame; `cases.js` and `caseview.js` cases; `moneymap.js`, `charts.js`; `admin.js`, `portal.js`, `auth.js` pages; `app.js` router.

## Demo mode
The links "admin demo" and "bank demo" under the sign-in form (kept small on purpose, so nobody mistakes demo data for the records of a run) answer API calls from `frontend/assets/demo/data.json`, recorded from the real backend on fictional cases. Rebuild after an API change: `python tools/build_demo_data.py`. It uses a temporary SQLite database, never the real one.

## Worked out in the browser, not stored by the service
- Priority (high, medium, low): `PRIORITY_RULE` in `ui.js`. The API has no risk score or confidence.
- Source of a timeline step (bank record, bank answer, read by AI, decided by rule) and unanswered requests: read from the step texts in `caseview.js`. If those texts change in `core/engine.py`, change them there too.

## Needs an API first
Officer approval or rejection of a freeze (by design the bank answers through the city), registering a new bank, password change, server-side notification settings and read marks.
