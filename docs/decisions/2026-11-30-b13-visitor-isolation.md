# B-13: Private culls for each visitor on a shared server

**Date:** 2026-11-30 · **Issue:** #42 · **Status:** implemented

## Problem

For the Beta Showcase, visitors open SelectIQ on their own phones from one shared server. The API had no notion of who a request came from:
- `GET /projects` listed every project in the database.
- Any project route accepted any project ID.

Before the fix, a second browser could reach **16 of the 18** project routes on someone else's cull. It could read the brief and filenames, view photos, change the brief, start analysis, submit choices and feedback, and **delete the cull** (HTTP 204).

## Decision

**Anonymous visitor cookie, no accounts.**
- On its first request, a browser receives `selectiq_visitor`: a random 256-bit token, HttpOnly, SameSite=Lax, `Path=/`, 180 days, and Secure when `SELECTIQ_VISITOR_COOKIE_SECURE=true`.
- A missing or malformed cookie is replaced with a fresh token, so that browser starts with an empty history.
- A cookie is used, not a custom header, because `<img>` thumbnail requests can't send headers.

**The owner is stored as a hash.**
- `projects.owner_hash` holds the SHA-256 of the token (migration `0010_visitor_isolation`, indexed).
- A copy of the database therefore doesn't contain usable cookies.

**Ownership is enforced at the data layer.**
- `VisitorMiddleware` (`api/visitor.py`) runs each request "acting as" that visitor through a context variable (`domain/access.py`).
- `SqlProjectRepository` applies three rules:
  - `get` returns `None` for another visitor's project;
  - `list_projects` filters to the acting visitor;
  - `delete_project` refuses another visitor's project.
- Every service already resolves its project through `repository.get` and turns `None` into "Project … was not found". As a result, every route answers another visitor exactly as it answers a missing project, which also hides whether that project exists.

**Why the data layer rather than a route dependency.** Background analysis runs in worker threads outside any request. Under this design it acts as the system and is unrestricted, as are scripts. A route-level check would have needed its own database lookup, which the existing tests (some override only one service, some use stubs) would have sent to the real development database.

**Policy for unowned projects.** Projects created before this change, or by scripts and fixtures, have no owner. They stay reachable by ID, which is an unguessable UUID, but appear in no visitor's list. A public deployment should start from a fresh database.

**Browser requirements.**
- Every frontend `fetch` sends `credentials: "include"` through the shared `withVisitor` helper.
- The API allows credentials only for the origins listed in `SELECTIQ_CORS_ORIGINS`.
- The page and the API must share a host name: `localhost` and `127.0.0.1` are different sites, so the SameSite cookie wouldn't be sent between them.

## TDD record

**Red** (before any implementation):

| Test | Result |
|---|---|
| `backend/tests/integration/test_visitor_isolation.py` | 12 of 14 failed |
| `test_visitor_isolation_migration.py` | Failed: revision `0010_visitor_isolation` didn't exist |
| `frontend/src/shared/api/client.credentials.test.tsx` | 5 of 5 failed: no request sent credentials |

The backend failures were:
- no `set-cookie`;
- a shared project list;
- a matching 404 for another visitor's project returned 200 instead;
- 16 of 18 routes leaked, including `DELETE` → 204;
- no CORS credentials.

**Caught in a real browser.** The first green Playwright run failed: `ComparisonPage.tsx` had its own `fetch`, without credentials, and the API correctly answered "Project … was not found". Two red tests were added:
- the comparison page sends the cookie;
- a source scan requires every `fetch(` in the app to go through `withVisitor(`.

Then the page was fixed.

**Changed existing assertions.** Two existing frontend tests compared the exact `fetch` options (`{ method: "DELETE" }` and `{ method: "POST" }`). They now expect `credentials: "include"` as well, which is stricter, not looser. No other existing test was changed.

**Green:**

| Suite | Result |
|---|---|
| Backend | 369 passed, 4 skipped (opt-in real models and absent private fixtures); 93% coverage |
| Frontend | 91 passed; tsc and build clean |
| Playwright | 7 passed in Chromium and 7 in WebKit, with the page and API on different origins |

## Isolation matrix

`test_another_browser_cannot_read_or_change_a_project_through_any_route` sends one valid request to every project route, read from the OpenAPI schema. A companion test fails if a new project route is added without an entry, so new routes can't skip the check.

## Limitations

- **Isolation is per browser, not per person.** Clearing cookies, using a private window or switching browsers starts a new, empty history. The old culls remain on the server until cleaned up.
- **Not a security boundary against the server operator**, who can read all projects.
- **First-request race:** two simultaneous first requests from a brand-new browser would receive two different tokens, and the last cookie set wins. The app creates a project only after a user action, so this isn't reachable in normal use.
