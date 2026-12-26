# wardenIQ — Test Intelligence Platform

[![CI](https://github.com/adlerqa/wardeniq/actions/workflows/ci.yml/badge.svg)](https://github.com/adlerqa/wardeniq/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Docker pulls](https://img.shields.io/docker/pulls/adlerqa/wardeniq)](https://hub.docker.com/r/adlerqa/wardeniq)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

> **QC for AI-built software.** Point wardenIQ at your requirement docs or Jira tickets
> and your code. It writes a structured test suite from them, then continuously checks
> your code against those tests — so you always know **what's covered,
> what's automated, and what's at risk.**

**`v1.0.0` — generally available.** Production-ready, supported and maintained by the
[AdlerQA](https://github.com/adlerqa) team, with semantic versioning and upgrade notes for
every release ([Support & releases](#support--releases)). Licensed **MIT**: fork it, run it
on-prem, use it commercially, no strings.

If wardenIQ looks useful, a ⭐ on the repo helps other testers find it.
Using it? [Share feedback or ask a question](https://github.com/adlerqa/wardeniq/discussions/343).

<a href="https://launchnest.io/p/wardeniq" target="_blank">
  <img src="https://launchnest.io/badge/wardeniq.svg?variant=listed" alt="wardenIQ on LaunchNest" width="220" height="56" />
</a>

![Upload a PRD, wardenIQ generates a grounded test suite](docs/assets/demo.gif)

<sub>Create a project, attach a PRD, and wardenIQ generates a typed test suite from it — functional, E2E, API and non-functional.</sub>

---

## The idea in 30 seconds

You wrote requirements. An LLM (or a teammate) wrote the code. **Does the code
actually do what the requirements asked?** wardenIQ answers that:

```
  Your docs                    wardenIQ                       Your repos
  (PRD/HLD/LLD)  ───────►  turns them into  ───────►  and checks the real code
                            a test suite               against every test case
                                 │
                                 ▼
             a live map of coverage, risk, and gaps you can act on
```

wardenIQ is a single lightweight app container — it doesn't bundle MongoDB into the
product itself. Point it at a **cloud MongoDB** (e.g. Atlas) and a hosted LLM and
that's the whole footprint (recommended — see
[Installation & deployment](docs/installation.md)). A fully
local, all-in-one demo mode (bundled MongoDB + local model, no cloud accounts needed)
is also available if you just want to try it out first — see
[Quick start](#quick-start-about-5-minutes) below.

---

## How it fits next to your PR reviewer

wardenIQ does not replace a PR reviewer such as CodeRabbit. They answer different questions,
and you can run both.

| | PR reviewer | wardenIQ |
|---|---|---|
| Question | What is wrong in this diff? | Does the code do what the requirements asked? |
| Works from | The pull request diff | Your requirement docs and your real code |
| Output | Line-level comments | Test cases marked covered / partial / uncovered, with the files read as evidence |
| Runs | Hosted service | Self-hosted, MIT, any model (Ollama, OpenAI, Anthropic, Gemini, Mistral, Groq, Bedrock) |

**One pilot, honestly reported.** On a single Authentication feature (12 frozen requirements)
wardenIQ generated 41 test cases in about 90 seconds, judged 34 of 41 as implemented, and flagged
a seeded security regression and an unseeded race-condition risk. CodeRabbit independently found
the same two issues from the diff. It was one feature, so treat it as a data point, not a
benchmark; it also exposed weak spots (such as poorly calibrated test-matching confidence) that we
are working on. Measuring generation quality properly is on the [roadmap](ROADMAP.md).

---

## What you can do with it

- **Generate test cases from docs** — upload PRD/HLD/LLD files (PDF, DOCX, Markdown);
  get **Functional, E2E, API, and Non-functional** cases. A *depth* dial sets how
  many; *focus sliders* set the mix. Before you confirm, a rough **cost estimate**
  (based on document size and case count) shows what a hosted model would charge —
  local Ollama runs show no dollar figure since cost isn't meaningful there.
- **Generate test cases from Jira** (new in v0.5.0) — pick a whole epic, or just the
  stories, tasks and bugs you want. Every case is labelled with the ticket line it
  tests, and when the run ends you see how many ticket lines have a test and which
  ones still don't. See [Jira integration](docs/jira.md).
- **Keep them clean & reusable** — cases are built from atomic **steps**; edit a step
  once and it updates everywhere. Duplicates are merged across features automatically.
- **Version safely** — re-upload changed docs as a new **version**; still-valid cases
  are kept, obsolete ones retired (in history), new ones added.
- **Analyze your code** — watch a project's repos and let the LLM map commits/PRs to
  the **test cases they impact** and the **coverage** a merged PR delivers.
- **Mind Map (deep analysis)** — reads your **actual production code** and, acting as
  an external reviewer, judges each feature: **covered / partial / uncovered**, with
  reasons and the exact files it read.
- **Track releases** — build a regression **cycle** from selected cases and track
  status per case.
- **Start Developing** — generate implementation code for a feature and open a PR
  (needs a write-scoped GitHub token).
- **See it all** — a dashboard with coverage %, automation %, per-project rollups, and
  a per-feature **PDF report**.

---

A dashboard rolls coverage and automation up across every project:

![wardenIQ dashboard — coverage and automation rollups across projects](docs/assets/dashboard.png)

Generated cases land in a reviewable, filterable library — each one typed, prioritised, and
built from atomic steps you can edit once and reuse everywhere:

![Test Cases — generated suite with type, step count and execution status](docs/assets/test-cases.png)

---

## Quick start (about 5 minutes)

The fastest way to see it work: a fully local trial with a bundled MongoDB and a small
local model — no cloud accounts, no API keys. There are two ways to start it.

### Option A — Run the published image from Docker Hub (no clone, no build)

wardenIQ is published on Docker Hub as
[`adlerqa/wardeniq`](https://hub.docker.com/r/adlerqa/wardeniq) (linux/amd64 and
linux/arm64). One command pulls it, downloads the few small config files it needs, asks
whether you want the all-in-one local trial or your own MongoDB, and starts it. All you
need is Docker Desktop (or Docker with Compose v2).

**macOS / Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/adlerqa/wardeniq/main/install.sh | bash
```

**Windows** (Command Prompt or PowerShell — same command either way):

```bat
powershell -c "irm https://raw.githubusercontent.com/adlerqa/wardeniq/main/install.ps1 | iex"
```

Then open **http://localhost:8001**. For the local trial choose the **bundled** mode when
the installer asks: it adds MongoDB and a local model, so the first start takes a few
minutes. Choose **bring your own MongoDB** to run just the app container against your
Atlas or self-managed MongoDB. `latest` always tracks the newest release; pin a version
with `WARDENIQ_TAG=1.0.0`. The options and the non-interactive variables are in
[Installation & deployment](docs/installation.md#prefer-a-pre-built-image-skip-the-local-build--recommended).
The notes below about the first launch and about Linux kernels ≥ 6.19 apply to the
bundled mode here too.

### Option B — Clone and build from source

```bash
git clone https://github.com/adlerqa/wardeniq.git wardenIQ && cd wardenIQ
cp .env.example .env        # no further edits needed — see note below
./run.sh                    # builds + starts everything
```

**On Windows**, no WSL or Git Bash needed — just Docker Desktop. Clone the repo, then
run this one line — it works the same whether typed into **Command Prompt or
PowerShell** (it explicitly invokes `powershell.exe`, so it doesn't matter which
shell you're already in, and the execution policy is bypassed for this one run only):

```bat
git clone https://github.com/adlerqa/wardeniq.git wardenIQ && cd wardenIQ
copy .env.example .env
powershell -ExecutionPolicy Bypass -File run.ps1
```

Then open **http://localhost:8001**.

> **You don't have to touch `.env` for this first run.** If you leave `APP_SECRET`
> unset/default, wardenIQ generates a strong one automatically on first boot and
> saves it back into `.env` for you (logged once to `docker logs -f warden-app`).
> It never runs with a known/default secret — it either generates a real one or
> refuses to start, so this is a genuine zero-edit first run, not a weaker one. Before
> a real deployment, open `.env` and confirm `APP_SECRET` looks like a long random
> string (it will, if it was auto-generated) — back that file up, since losing it
> invalidates sessions and locks you out of any encrypted settings (API keys, SMTP
> password) already saved.

> **First launch takes a few minutes** — it initializes the MongoDB replica set and
> downloads the local models. Grab a coffee; it's a one-time cost.

> **Docker Desktop on a Linux kernel ≥ 6.19?** The bundled MongoDB/mongot stack
> cannot start — MongoDB's `tcmalloc` allocator has a known incompatibility with
> kernel ≥ 6.19, and there is currently no bundled MongoDB/mongot version
> combination that avoids it. This is an upstream limitation, not a wardenIQ bug
> (tracked in [#27](https://github.com/adlerqa/wardeniq/issues/27)); `run.sh`
> detects it and refuses to start with an explanation rather than failing silently.
> Check your kernel with `docker info --format '{{.KernelVersion}}'`. If you're
> affected, the supported path is an **external MongoDB** (Atlas M10+ or
> self-managed with `mongot`) instead of the bundled stack — see
> [Installation & deployment](docs/installation.md#cloud--lightweight-deployment-recommended-for-real-use).
> See [Troubleshooting](docs/troubleshooting.md) if you're already running the
> affected stack and need to recover admin access.

### Signing in the very first time

wardenIQ always requires a login. When SMTP (email delivery) is not yet set up, there's
no email to send a sign-in code to, so the application displays a Username/Password
screen for a single **local admin** account instead of the emailed-code screen.

To sign in the very first time:
1. On the login screen, enter the default administrator credentials:
   - **Username**: `admin`
   - **Password**: `admin123`
2. You'll immediately be asked to **set a new password**. This step is mandatory and
   can't be skipped or closed — `admin123` is a public, well-known default (it's in
   this very README), so wardenIQ won't let it stay active silently. Pick one (8+
   characters, with a letter and a number) and save it; that's what you'll use for
   local sign-in from then on.
3. Once you're in, navigate to **Configuration → Email** and set up your SMTP
   details. Once email delivery is configured, wardenIQ automatically disables
   password login entirely and switches every sign-in (including yours) to the
   standard passwordless email OTP flow — a one-time 6-digit code per login.

Prefer to seed the admin ahead of time? Set `ADMIN_EMAIL=you@company.com` in `.env`.

> **Email sign-in codes before SMTP is set up.** Without SMTP, a one-time code is
> printed to the server log (`docker logs warden-app`) only for the bootstrap admin
> (the first account, or the `ADMIN_EMAIL` admin) — it is never shown on the sign-in
> screen, and other accounts receive no code. For a throwaway demo/evaluation install
> you can opt in to showing every code on the sign-in screen with `OTP_DEV_CODES=true`;
> that setting is ignored when `APP_ENV=production`.

> **Changed your mind about your password later?** Use **Change password** in the
> profile menu (top-right, next to Sign out) — only shown for the local `admin`
> account; email-based users sign in with a code and have no password to change.

> **Only one admin, and want to disable/hand off that local account?** The Users
> page won't let the sole active admin disable themselves — that would lock
> everyone out of the app. Instead it shows **"Add admin to unlock"**: invite a real
> email address with the Admin role, have them accept the invite and sign in, and
> the local admin's Disable/Delete options unlock automatically once a second
> active admin exists.

> **Want to look around first?** Click **Load demo project** on the Projects page. It adds
> the sample password-reset PRD with 17 ready-made test cases, so you can explore test
> cases, steps and coverage without waiting for a model to generate anything. The cases
> were written ahead of time from the sample PRD, not generated by your model, so expect
> your own runs to differ. Delete the project whenever you like.

> **No PRD handy?** Upload [`examples/sample-prd.md`](examples/sample-prd.md) when
> you create your first feature — a small password-reset PRD detailed enough to
> generate Functional, E2E, API, and Non-functional test cases, so you can see the
> whole flow work without writing a requirement document of your own first.

> **Got it running?** We'd like to hear how it went, good or bad. Which model did you
> use, did the test cases match your docs, and what got in the way? Two lines in
> [this discussion](https://github.com/adlerqa/wardeniq/discussions/343) is plenty.
> We read every reply.

---

Bring your own model — Ollama, OpenAI, Anthropic, Gemini, Mistral, Groq, DeepSeek, NVIDIA, a local llama.cpp server or Bedrock, all
configured in the same place:

![Configuration — LLM provider, model and embedding settings](docs/assets/configuration.png)

> **Running this for real?** Don't use the bundled stack. Point wardenIQ at a cloud
> MongoDB and a hosted LLM and the only thing you run is the app container itself.
> See **[Installation & deployment](docs/installation.md)**.

---

## Key concepts (glossary)

- **Project** — a workspace for one product/team: its features, repos, and results.
- **Feature** — one unit of behavior, created from your uploaded docs. Has **versions**.
- **Test case** — a typed check (Functional / E2E / API / Non-functional) built from **steps**.
- **Step** — an atomic, reusable action/expected-result. Shared and deduplicated across cases.
- **Coverage %** — how much of your test suite the code (via mapped PRs) actually exercises.
- **Automation %** — how much is covered by developer-written automated tests.
- **Impact analysis** — which test cases a given commit/PR touches.
- **Mind Map** — an external-reviewer pass over real production code: covered/partial/uncovered.
- **Cycle** — a release regression run assembled from selected cases, tracked per case.

---

## Documentation

| Guide | What's in it |
|---|---|
| **[Installation & deployment](docs/installation.md)** | Requirements, cloud deployment (recommended), the local trial, running the pre-built image |
| **[Configuration](docs/configuration.md)** | Every `.env` value, bringing your own LLM, roles & access, accuracy knobs |
| **[Your first run](docs/getting-started.md)** | Guided tour — project, repos, first feature, generation, Mind Map |
| **[Architecture & internals](docs/architecture.md)** | How Mind Map reads your codebase, measuring accuracy, HA & production, project layout |
| **[Jira integration](docs/jira.md)** | Generate test cases from Jira epics and tickets, and match pull requests to a feature by its Jira key |
| **[Troubleshooting](docs/troubleshooting.md)** | Common problems and what they mean |

---

## Contributing

wardenIQ is MIT-licensed and contributions are genuinely welcome.

- **New here?** Start with the [good first issues](https://github.com/adlerqa/wardeniq/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) — each one has context, acceptance criteria and pointers to the relevant files.
- **Read** [CONTRIBUTING.md](CONTRIBUTING.md) for the development workflow. The whole stack runs in Docker Compose; you don't need Python, Node or MongoDB installed locally.
- **Picked up an issue?** Star the repo while you're there. Stars are how new
  contributors and users find the project, and they're the one number people
  check before trying it.
- **Found a security issue?** Don't open a public issue — see [SECURITY.md](SECURITY.md).

---

## Support & releases

wardenIQ is **generally available** since v1.0 and is actively maintained by the AdlerQA
team. It is built to run in production, on your own infrastructure.

- **Versioning.** wardenIQ follows [semantic versioning](https://semver.org). Minor and patch
  releases are backward compatible: your data, `.env` settings and API keep working, and
  database changes are applied automatically when the new version starts. Breaking changes
  happen only in a major release, and [CHANGELOG.md](CHANGELOG.md) lists the upgrade steps.
- **Supported versions.** The latest 1.x release receives bug and security fixes. Fixes land
  on `main` and ship in the next release.
- **Upgrading.** Pull the new image and restart; see
  [Upgrading](docs/installation.md#upgrading).
- **Getting help.** Report bugs in [GitHub issues](https://github.com/adlerqa/wardeniq/issues)
  and ask questions in [Discussions](https://github.com/adlerqa/wardeniq/discussions).
  Report security issues privately, as described in [SECURITY.md](SECURITY.md).
- **Good to know.** Generation speed and quality depend on the model you choose (a hosted
  model or a larger local one gives the best results). Private repositories need a GitHub
  or GitLab token. Mapping code to requirements works best with descriptive requirement
  docs.

See [ROADMAP.md](ROADMAP.md) for what's coming next and where you can help.

## License

[MIT](LICENSE) — free for commercial and non-commercial use.

> wardenIQ builds on MongoDB Community Server, mongot, and Ollama, each under its own
> license. wardenIQ does not redistribute those images; Compose pulls them at runtime.
