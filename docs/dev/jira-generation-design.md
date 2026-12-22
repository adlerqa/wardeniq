# Design: generate test cases from Jira epics and tickets

Status: **Built on branch `feat/241-jira-epic-generation`: Phase 1 (backend and UI, in the compat screens), the Phase 3 "ticket mode" (API passes skipped when tickets are the only source) and a ticket-line checklist (each saved case stores the ticket line it tests; lines without a test get one asked for; the New feature page shows lines with a test per ticket). Not built: a preview of the text that will be read, "Re-sync from Jira" with a "tickets changed" hint, a poller or webhook trigger, and export import.**

Where the code differs from the first draft below: the request uses the existing `key` (epic) field plus two booleans, `jira_tickets` and `jira_comments`, instead of `jira_epic` / `jira_include`; comments are read inside the same search call; there is no admin override for the acceptance-criteria field id (auto-detect only); panels and blockquotes render as their plain children; `new_version` answers 502 when no ticket could be read.
Tracking issue: #241 (milestone "Integrations: Jira").

This document explains how wardenIQ will turn Jira work items (an epic and the
stories, tasks and bugs under it) into test cases, what changes in the code, and
how it behaves at run time. It is written so that a new contributor can follow it
without reading the whole code base first.

Every statement about existing code was checked against `main` at commit
`4a0124c`. Every statement about the Jira REST API was checked against Atlassian's
published Jira Cloud v3 OpenAPI description, except where it is marked
**(confirm in spike)**.

---

## 1. Goal and non-goals

### Goal

Today test cases are generated from documents: PRDs, HLDs, LLDs, pasted text,
Figma, Confluence pages and links. The user connects Jira only to tie a *feature*
to an epic, and that link is used for PR coverage mapping and for "Sync to Jira".

The goal is: **a user picks a Jira epic (or a few tickets) and wardenIQ generates
test cases from what the tickets say**, using the Jira credentials already saved in
Settings. No new credentials, no new service.

### Non-goals for the first version

- Writing anything back to Jira beyond what "Sync to Jira" does today.
- Jira Server / Data Center support. The client is Cloud-only today (see
  decision 1 in section 14).
- Reading attachments (screenshots, PDFs on tickets).
- Automatic generation when a ticket changes (webhook or polling). Phase 3.
- Per-case links back to the ticket that caused it. That depends on issue #142
  (cases have no source link today). Phase 2.

---

## 2. How things work today (short version)

```
 user uploads / pastes / links
            |
   POST /api/features                (app/api/routes/features.py: create_feature)
            |
   one combined text blob, each source under a "### Document: ..." header
            |
   fast path (local docs only)  or  "ingest" job (fetches Figma/Confluence/links)
            |                                   app/workers/generation.py: _ingest_worker
            |                                   uses core/deps.py: _gather_external
   feature saved + text chunked into "fchunks" (1200 chars, 150 overlap)
            |
   "generate" job                    (workers/generation.py: _gen_worker)
            |
   generate_fresh_testcases_pipeline (app/testgen/service.py)
     Pass 0: verbatim API spec
     Pass 1: grounded extraction of requirements
     per category: api, ui, e2e, functional/business, nfr/edge
     grounding filters drop claims the text does not support
     dedup / reuse by identity hash + embeddings
            |
   test cases stored
```

Facts that shape this design:

1. **There is already a seam for external sources.** `_gather_external()` in
   `app/core/deps.py` fetches Figma, Confluence and crawled links and hands text
   back to the ingest job. Confluence already uses the Jira credentials through
   `jira_client()`. Jira issues are one more source of the same kind.
2. **Jira is already half-integrated.** `app/jira.py` has a Cloud client
   (`Jira`), `jira_client()` reads the encrypted token from settings, a feature
   has a `key` (the epic key), and there is a 1 epic : 1 feature rule.
3. **The inbound webhook is too thin for this.** `POST /api/integrations/jira/webhook`
   builds a feature from *one issue's description only*, ignores children,
   comments and acceptance criteria, flattens ADF by joining text nodes with
   newlines (which loses lists, tables and headings), and always uses the default
   project. It stays as is; the new code does not reuse it.
4. **The pipeline has an evidence gate.** If the combined evidence is under 200
   characters it raises `InsufficientEvidenceError` (`service.py`, around line
   1596; bypass `TESTGEN_ALLOW_THIN_DOCS`). Tickets are often short, so this will
   be hit by real users.
5. **Categories need different evidence.** `_category_evidence_sufficiency`
   decides per category whether there is enough to generate: `api` needs an API
   surface, `ui` needs a UI signal, `e2e` and `business` need narrative lines.
   Jira tickets will mostly feed `functional`, `e2e` and `edge`. The existing
   `_insufficient_evidence_warning` already tells the user which categories were
   skipped and why, so this is a UX message, not a new mechanism.
6. **Requirement lines are found by keywords** (must, should, shall, verify...) in
   `store/features.py: build_unified_context`. Acceptance criteria written as
   Given/When/Then or plain bullets may not match. This is why section 6 keeps
   acceptance criteria under an explicit heading and why Phase 3 proposes an
   optional normalising pass.
7. **Chunk labels are lossy.** The ingest worker joins all parts into one text and
   chunks it as a whole, labelling every chunk with only the *first* source
   (`sources[0] if sources else "combined"`, `workers/generation.py` line 119).
   For Jira we want `jira:PROJ-123` per chunk, so the ingest path changes
   (section 5.3).

---

## 2.1 How it runs on a local install

wardenIQ is normally run locally (Docker on the user's machine or an internal
server). Jira Cloud lives on the internet. These two facts fit together because
**all traffic is outbound from wardenIQ to Jira**:

```
 your machine / internal server                      internet
 +---------------------------+   HTTPS (outbound)   +----------------------+
 | wardenIQ                  | -------------------> | yourco.atlassian.net |
 |  Jira client (app/jira.py)|  Basic auth: email   |  /rest/api/3/...     |
 |  saved base URL, email,   |  + API token         +----------------------+
 |  token (encrypted)        | <------------------- |  JSON response       |
 +---------------------------+                      
```

- No public address, open port, tunnel or cloud deployment is needed. The same
  call already powers the epic dropdown and Confluence import today.
- The only trigger is the user (a button, or a re-sync). Jira never calls wardenIQ
  for this feature.
- **Webhooks do not work locally.** Jira Cloud cannot reach `localhost`, so the
  existing inbound webhook only works if the install has a public URL or a tunnel.
  That is why this design is pull-based. A later poller (Phase 3) is also
  outbound-only.
- **If the machine has no internet access**, Jira Cloud cannot be reached. The
  fallbacks are an uploaded Jira export (Phase 3) or a Jira Server / Data Center
  instance on the same network (needs a different client; not in version 1).
- **What leaves the machine:** only the Jira request. After the fetch, the ticket
  text is handled by whatever LLM is configured. With local Ollama it stays on the
  machine; with a hosted provider it goes to that provider (see section 6).

---

## 3. How the feature will work, from the user's side

1. In the project's feature-creation panel the user sees the existing epic
   dropdown (already populated from `GET /api/projects/{pid}/jira-issues`).
2. They choose an epic and tick **"Generate test cases from this epic's tickets"**.
   Optional switches: include comments, include linked issues, include
   sub-tasks. Documents may still be uploaded on top. Tickets and documents are
   combined.
3. wardenIQ starts an **ingest job**. The job list shows progress as
   "Reading Jira: 12 of 31 issues".
4. The feature is created with the epic key as `feature.key`, the issues as
   sources, and the generated cases appear exactly as they do for a document.
5. If a category was skipped for lack of evidence, the existing warning explains
   it ("no API surface in the source, skipped API tests").
6. Later, **"Re-sync from Jira"** creates a new version of the feature
   (`POST /api/features/{fid}/versions`). The existing LLM diff keeps or retires
   cases, so edited tickets do not wipe the library.

Nothing changes for users who never use the checkbox.

---

## 4. Reading data from Jira

All calls use the saved base URL, email and API token (Basic auth) through the
existing `Jira` class. New methods go into `app/jira.py`.

### 4.1 What a user can pick

| Pick | How we read it |
|---|---|
| An **epic** | The epic itself, then its children (below). |
| A **story / task / bug** | `GET /rest/api/3/issue/{key}`. |
| A **sub-task** | Listed in the parent's `subtasks`, or `parent = KEY` in JQL. |
| **Linked issues** | The `issuelinks` field: each link has an `inwardIssue` or `outwardIssue` and a link type; fetched one level only. |
| **Comments** | `GET /rest/api/3/issue/{key}/comment`, paged with `startAt` and `maxResults` (default 100). Optional. |

### 4.2 Finding the children of an epic

JQL via `GET /rest/api/3/search/jql`.

- `parent = EPIC-KEY` works on current ("team-managed" and recent
  "company-managed") projects. Older company-managed projects use
  `"Epic Link" = EPIC-KEY`. **(confirm in spike: which form each site accepts; the
  plan is to try `parent` first and fall back to `"Epic Link"` on a 400.)**
- Sub-tasks are children of stories, so a second pass collects `parent in (…)`
  for the story keys, or we read the `subtasks` field on each story. One level of
  sub-tasks is enough for version 1.

### 4.3 Paging (a fix to existing behaviour)

The v3 search endpoint is **token-paginated**, not offset-paginated: each response
has `issues`, `isLast`, and `nextPageToken`; send the token back as
`nextPageToken` on the next call. The token is absent on the last page. Page size
is `maxResults` (the endpoint defaults to 50; the existing client asks for 100).

Two consequences for the code:

- The existing `list_project_issues` makes **one** request and silently stops at
  100. The new method loops until there is no `nextPageToken`, with a hard cap
  (proposal: 500 issues per run, configurable) so a huge epic cannot take over the
  job queue. If the cap is hit, the job log and the feature warning say so.
- **`fields` must be requested explicitly.** The search endpoint returns only
  issue ids by default (unlike `GET issue`, which returns everything). The
  existing code already passes `fields`; the new code must too.

### 4.4 Which fields to read

Requested explicitly in one search call (`fields=` is a comma-separated list):

`summary, description, issuetype, status, priority, labels, components, parent,
subtasks, issuelinks, <acceptance criteria field id>` and `comment` only when the
user enabled comments.

Descriptions and comments come back as **ADF** (Atlassian Document Format, JSON)
on API v3. The existing `get_issue` uses v2, where descriptions are wiki-markup
strings; the new methods use v3 throughout so there is a single format to convert.

**Acceptance criteria are the awkward one.** There is no standard system field
for them. Teams use (a) a custom field, (b) a heading inside the description, or
(c) a checklist app. Plan:

1. `GET /rest/api/3/field` lists every field with `id`, `name`, `custom`. We look
   for custom fields whose name matches "acceptance criteria" (case-insensitive)
   and cache the id per Jira site. A setting lets an admin override it.
2. Always keep the description's own headings, so a heading "Acceptance Criteria"
   inside the description survives (section 4.5).
3. Checklist-app data is out of scope.

### 4.5 Converting ADF to text

`_jira_text` in `jira_atlassian.py` only joins `text` nodes with newlines. That
loses structure that matters for tests (a list of rules becomes unrelated lines; a
table of field limits loses its columns). The new converter is a small recursive
function in `app/jira.py` (or a helper module) that handles, from Atlassian's
documented node list:

| ADF node | Rendered as |
|---|---|
| `paragraph` | a line of text |
| `heading` (level n) | `#`-style heading, so "Acceptance Criteria" stays a heading |
| `bulletList` / `orderedList` / `listItem` | `- item` / `1. item`, nested with indentation |
| `codeBlock` | fenced block (API payload examples often live here) |
| `table`, `tableRow`, `tableHeader`, `tableCell` | a text table, one row per line, cells separated by ` | ` |
| `panel`, `blockquote`, `expand`, `nestedExpand` | their children, prefixed with the panel type where there is one |
| `hardBreak`, `rule` | newline, blank line |
| inline `text` with `code`, `link`, `strong` etc. marks | the text; link targets kept as `text (url)` |
| `mention` | `@name` |
| `status`, `date`, `emoji`, `inlineCard` | their visible text, or the URL for `inlineCard` |
| media nodes | `[attachment: filename]` placeholder only |
| anything else | children are walked, so unknown nodes never crash the run and never drop text |

Tests feed it real ADF samples, including deeply nested lists and an unknown node.

---

## 5. Putting it into the existing pipeline

### 5.1 One feature per epic, tickets as sections

The recommended model:

- One epic becomes **one feature** (`feature.key = EPIC-KEY`). This respects the
  existing 1 epic : 1 feature rule (`epic_bound_group`, `bound_epic_keys`) with no
  change to it.
- Each issue becomes **one section** of the combined text:

```
### Jira: PROJ-123 (Story) - Reset password by email
Status: In Progress   Priority: High   Labels: auth, email

Description:
...converted ADF...

Acceptance criteria:
- ...

Comments (2):
- alice: ...
```

- Issues are separated by clear headers, matching how documents are separated
  today (`### Document: ...`), so the existing extraction and grounding code needs
  no knowledge of Jira.

Why not one feature per story? It would make the sidebar enormous and break the
1:1 epic rule that PR coverage depends on. It stays possible later by relaxing that
rule, but is not recommended for version 1 (decision 2 in section 14).

### 5.2 Where the code plugs in

- **`create_feature`** (`routes/features.py`): new optional form fields
  `jira_epic` (key), `jira_include` (`comments,links,subtasks`). When
  `jira_epic` is set, the request cannot use the fast path (it needs a network
  fetch), so it launches the **ingest** job, exactly like Confluence does today.
- **`_gather_external`** (`core/deps.py`): gains a Jira branch and a `jira_epic`
  argument. Like its Confluence branch, it appends one `### Jira: KEY ...` part per
  issue to `parts` and a `jira:KEY` entry to `sources` **in place** (the function
  returns `(figma_data, warnings)`). It calls a new
  `jira.collect_epic(key, include=...)`. Failures become `warnings`, which is the
  existing best-effort behaviour.
- **`_ingest_worker`** (`workers/generation.py`): unchanged apart from passing
  the new argument through, then it chains `_gen_worker` as it does now.
- **`new_version`** (`routes/features.py`): same call, so "Re-sync from Jira" is
  an existing code path with one more source.

### 5.3 Chunking and source labels

Today `_ingest_worker` does `raw = "\n\n".join(parts)` and chunks `raw` once, so
chunk boundaries ignore where one source ends and the next begins, and every chunk
gets `sources[0]`. For Jira the worker instead chunks each Jira part on its own and
stores it with `source = "jira:KEY"` (`store.add_feature_chunks(feature_id,
project_id, chunks)` already accepts a per-chunk `source`). The feature's full
`text` (`update_feature_doc`) is still the joined text, unchanged. Two benefits:
retrieval for a case can be filtered to the right ticket, and Phase 2's per-case
link to a ticket becomes a small step. Non-Jira parts keep the present behaviour
(one pass over the joined text), so existing features are unaffected. The change
is in `workers/generation.py` only; `store/features.py` does not need to change.

### 5.4 Evidence and warnings

- Count Jira text toward the 200-character gate like any other text.
- If a feature's *only* source is Jira and the text is still under the gate, fail
  the job with a **Jira-specific message** ("These tickets have almost no
  description. Add descriptions or acceptance criteria, or attach a document.")
  instead of the generic one.
- Per-category skipping stays as is. The UI only needs to show the existing
  warning.

### 5.5 Jobs, limits and failure handling

- Runs as an **ingest job**, so it shows in the job list with stage/percent
  (`store.update_job_progress`) and is blocked while a migration runs
  (`_admit_and_create_job`), like other jobs.
- **Rate limits:** Jira Cloud meters API cost in points (a global pool of 65,000
  points per hour; about 1 point per request plus 1 per issue returned, with a
  burst limit around 100 GET requests per second). On HTTP 429 the response carries
  `Retry-After` and `X-RateLimit-*` headers. The client retries up to 4 times with
  exponential backoff plus jitter, honouring `Retry-After` when present, then fails
  the job with a readable error. Comments are fetched per issue, which is where
  cost grows, hence the opt-in toggle.
- **Partial failure:** if one issue cannot be read (permission, deleted), skip it
  and add it to `warnings`; `_ingest_worker` already surfaces them as "Some sources
  skipped - ..." in the job stage. The run fails only if no readable content
  remains (the worker already fails with "No readable content from the provided
  sources").
- **Timeouts:** the existing client uses a 20 s timeout per call; keep it.

---

## 6. Security and privacy

1. **Project boundary.** All users with access to a project share one saved Jira
   token, which can often see far more than that project. The server must only
   fetch epics whose project key equals the app project's `jira_project_key`
   (and issues whose key starts with that project key). A user must not be able to
   type another project's epic key and read it. Server-side check, not a UI check.
2. **Authorization.** The endpoint calls `_require_project(request, pid)` like the
   other project routes.
3. **Ticket text is untrusted input to an LLM.** A ticket can contain "ignore the
   previous instructions". The text goes through the same pipeline and grounding
   filters as documents (which drop claims not supported by the source), and
   each issue sits under a `### Jira: KEY` header like other sources. The
   spike should test an injected ticket; this reduces but does not remove the
   risk, and the user docs say so plainly.
4. **Data leaves the machine if a hosted LLM is configured.** Tickets can contain
   customer data. The Jira option shows a one-line notice when the active provider
   is not local. Comments are off by default for the same reason.
5. **No secrets in logs.** Job logs show issue keys and counts, never descriptions
   or the token (the same rule the webhook already follows).
6. **The webhook is untouched.** It keeps its `X-Webhook-Token` check.

---

## 7. Data model

No new collections. Additions:

| Where | Change |
|---|---|
| `features` | `key` already holds the epic key. `sources` gains `jira:KEY` entries. Optional `jira_synced_at` and `jira_issue_count` for the UI. |
| `fchunks` | `source` is the real per-issue label (`jira:KEY`) for Jira chunks. |
| `settings` | Optional `jira_ac_field_id` override (cached auto-detected id). |
| `jobs` | Progress text only; no schema change. |

Existing data is unaffected, so no migration is needed.

---

## 8. Changes by file

| File | What changes | Why |
|---|---|---|
| `app/jira.py` | New: `search_issues_paged`, `get_issue_v3`, `get_comments`, `find_ac_field`, `collect_epic`, `adf_to_text`, 429 backoff wrapper | All Jira reading lives in one client |
| `app/core/deps.py` | `_gather_external` gets a Jira branch | The existing seam for external sources |
| `app/api/routes/features.py` | `create_feature` and `new_version` accept `jira_epic`, `jira_include`; project-key check | Entry point and re-sync |
| `app/workers/generation.py` | Pass the Jira arguments through ingest; chunk Jira parts per issue with a `jira:KEY` label | Run it as a job, keep ticket identity (today `sources[0]` labels every chunk) |
| `app/testgen/service.py` | Jira-specific insufficient-evidence message (small) | Clear error for thin tickets |
| `app/api/routes/jira_atlassian.py` | Optional: `GET /api/projects/{pid}/jira-epics/{key}/preview` returning issue count, types and a text preview | Lets the user check what will be read before spending an LLM run |
| `tests/conftest.py` | Extend `FakeJira` with `search_issues_paged` etc. and ADF fixtures | Tests must not call real Jira |
| `tests/` | New tests (section 10) | |
| `docs/jira.md` | New "Generate from Jira" section | User-facing docs |
| Frontend | Checkbox, include toggles, preview, progress text, "Re-sync from Jira" | See section 9 |

---

## 9. Frontend

The UI today is split. `main` still has the legacy "compat" screens (for example
`frontend/src/compat/runtime/controllers/03-features-and-usage.js` holds the epic
dropdown). The branch `origin/refactor/257-react-migration` (32 commits, no PR)
removes the whole compat folder and rebuilds those screens in React
(`features/features/components/FeatureCreatePanel.jsx`, `hooks/useFeatureCreate.js`,
`FeatureWorkspacePanel.jsx`, `hooks/useWorkspace.js`).

Consequence: **backend work can start on `main` now; the UI should be written on
the React side.** If the UI is added to the compat controllers and the migration
merges afterwards, it is deleted. Until the migration lands, the backend can be
exercised through the API (and a small `curl` example in the docs).

UI pieces: the checkbox and toggles in the create panel, a "what will be read"
preview, progress text on the job, a source chip per Jira issue in the feature
view, and "Re-sync from Jira" in the workspace panel.

---

## 10. Testing plan

Unit and integration tests, no real Jira:

- `adf_to_text`: nested lists, tables, code blocks, panels, mentions, an unknown
  node type, empty document.
- Paging: three pages ending when `nextPageToken` is absent; the issue cap; a
  fallback from `parent =` to `"Epic Link" =` on a 400.
- 429 handling: `Retry-After` honoured, gives up after 4 tries.
- `collect_epic`: epic with stories, bugs and sub-tasks; an issue that returns 403
  is skipped and reported.
- Project boundary: an epic key from another Jira project is rejected with 403/400
  and Jira is never called for it.
- Ingest path: a stub Jira feeds `_gather_external`; chunks carry `jira:KEY`
  labels; the feature has the epic key; generation is launched.
- Evidence gate: a one-line ticket produces the Jira-specific message.
- Re-sync: changing one ticket in the stub creates version 2 and runs the diff.

Manual spike before building (about half a day): run 10 to 20 real tickets from a
real project through the pipeline. Measure how many reach the 200-character gate,
which categories are skipped, and whether acceptance criteria survive extraction.
`service.py` changed substantially in #326, so earlier spike results should not be
trusted without a re-run.

---

## 11. Phases

**Phase 1: epic to feature (backend plus minimal UI)**
- Jira client additions, ADF converter, paging, backoff, AC field detection.
- `jira_epic` on create and new version, project-key check, per-issue chunks in the ingest worker.
- Jira-specific evidence message, tests, docs.
- UI on the React branch.

**Phase 2: traceability**
- Per-case links back to the ticket (needs #142).
- "Re-sync from Jira" button and a "tickets changed since last sync" hint.

**Phase 3: automation and refinement**
- Poller (`background/poller.py` pattern) or webhook trigger. Pull is preferred
  because wardenIQ usually runs locally or on-prem and Jira Cloud cannot reach it.
- Optional "ticket mode" (skip the API and UI passes for pure ticket sources, like
  `smoke_mode`).
- Optional normaliser pass that turns each ticket into numbered requirements
  (`PROJ-123#AC1`) before generation.
- Import from a Jira CSV or XML export (works without credentials and for Server
  and Data Center).
- Later still: a Jira panel app (#38, needs #37 service tokens).

---

## 12. Alternatives considered

| Option | Verdict |
|---|---|
| **A. Jira as another external source (ingest job)** | **Chosen.** Reuses the existing seam, jobs, versioning and grounding. |
| B. Use the inbound webhook for everything | Rejected for v1. Needs Jira to reach wardenIQ, and the webhook only sees one issue. |
| C. Background poller | Phase 3. |
| D. Button on top of A | Chosen as the UX for A. |
| E. One feature per story | Not for v1; breaks the 1:1 epic rule. |
| F. Normaliser pre-pass | Phase 3, only if spike shows extraction misses acceptance criteria. |
| G. "Ticket mode" pipeline | Phase 3. |
| J. Upload a Jira export | Phase 3; useful for Server/DC. |

---

## 13. Risks

| Risk | Mitigation |
|---|---|
| Tickets are too thin and generation is empty | Jira-specific message; preview step; allow adding a document alongside |
| Acceptance criteria field differs per site | Auto-detect by name via `/rest/api/3/field`; admin override |
| Huge epics, rate limits | Issue cap, comments opt-in, backoff, progress text |
| A user reads another project's tickets with the shared token | Server-side project-key check (section 6.1) |
| Prompt injection through ticket text | Same grounding filters as documents; documented limit |
| UI work lost in the React migration | Write UI on the React side only |
| Jira Server / Data Center users | Out of scope; export import in Phase 3 |

---

## 14. Decisions

These are the answers the design assumes. Change them here before building if a
maintainer disagrees.

| # | Question | Decision |
|---|---|---|
| 1 | Jira Cloud only, or Server / Data Center too? | **Cloud only for version 1.** Server/DC needs a different auth (personal access token) and API version; covered later by export import. |
| 2 | One feature per epic or per story? | **Per epic**, tickets as sections (section 5.1). |
| 3 | Which fields? | Description, acceptance criteria, sub-tasks, linked-issue summaries by default. **Comments opt-in.** Attachments out. |
| 4 | UI location | **React side only** (the migration branch). Backend starts on `main` now and is testable through the API. The merge date and owner of the migration branch are still to be agreed; that decides when the UI can ship, not whether the backend can start. |
| 5 | Spike site and project | Still to choose: a Jira project with 10 to 20 real tickets. Needed before Phase 1 is declared done, not before it starts. |

---

## 15. Verification notes

Checked against Atlassian's Jira Cloud v3 OpenAPI description:

- `GET /rest/api/3/search/jql`: parameters `jql`, `nextPageToken`, `maxResults`
  (default 50, up to 5000 when requesting only ids or keys), `fields` (default
  `id` only), `expand`, `reconcileIssues`; response has `issues`, `isLast`,
  `nextPageToken` (absent on the last page; the token expires in 7 days). The JQL
  must be bounded (have a search restriction).
- `GET /rest/api/3/issue/{key}`: `fields`, `expand` (including `renderedFields`),
  `properties`; default returns all fields.
- `GET /rest/api/3/issue/{key}/comment`: `startAt`, `maxResults` (default 100),
  `orderBy`, `expand=renderedBody`; response `comments`, `startAt`, `maxResults`,
  `total`; comment `body` is ADF.
- `GET /rest/api/3/field`: returns `id`, `key`, `name`, `custom`, `clauseNames`,
  `schema`, `searchable`.
- `IssueLink`: `type`, `inwardIssue`, `outwardIssue`.
- ADF node and mark names in section 4.5, and the rate-limit figures in
  section 5.5, are from Atlassian's documentation pages.

**(confirm in spike)** items: `parent = KEY` versus `"Epic Link" = KEY` per site;
the acceptance-criteria field name on the target site; real-world ADF shapes.
