# Configuration

Environment variables, model providers, roles and the accuracy knobs.

---

### Setting your `.env` values — the ways to do it

`.env` is a plain-text `KEY=value` file the app reads at startup. You have several
options for getting your own values into it; **pre-seeding it before the installer
runs is recommended** because everything is correct on first boot with no restart.

#### 1) Pre-seed `.env` before the installer runs (recommended)

The installer only copies `.env.example → .env` when `.env` doesn't already exist —
so if you drop your own `.env` into the target folder first, the installer leaves it
alone and starts the stack with your values. You only need to include the variables
you want to override from defaults; everything else falls back to `.env.example` /
Compose defaults. `APP_SECRET` is auto-generated on first boot, so don't set it
by hand.

**macOS/Linux (bundled — zero cloud accounts):**
```bash
mkdir wardeniq
cat > wardeniq/.env <<'EOF'
ADMIN_EMAIL=you@company.com
GEN_MODEL=qwen2.5:7b
EMBED_MODEL=nomic-embed-text
GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
EOF
curl -fsSL https://raw.githubusercontent.com/adlerqa/wardeniq/main/install.sh | bash -s -- --bundled
```

**macOS/Linux (bring your own MongoDB):**
```bash
mkdir wardeniq
cat > wardeniq/.env <<'EOF'
MONGO_URI=mongodb+srv://USER:PASS@your-cluster.mongodb.net/?retryWrites=true&w=majority
ADMIN_EMAIL=you@company.com
GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
EOF
curl -fsSL https://raw.githubusercontent.com/adlerqa/wardeniq/main/install.sh | WARDENIQ_MODE=byo bash
```

`WARDENIQ_MODE=byo` is required here: a piped install can't show the mode prompt and
otherwise defaults to the bundled stack, ignoring your `MONGO_URI`. The single-quoted
heredoc (`<<'EOF'`) is important — it stops the shell from expanding
`$` inside your values, which matters if a token or connection string contains `$` or
other shell metacharacters.

**Windows (bundled):**
```powershell
New-Item -ItemType Directory -Force wardeniq | Out-Null
@'
ADMIN_EMAIL=you@company.com
GEN_MODEL=qwen2.5:7b
EMBED_MODEL=nomic-embed-text
GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
'@ | Set-Content -Path wardeniq\.env -Encoding ASCII
powershell -c "$env:WARDENIQ_BUNDLED=1; irm https://raw.githubusercontent.com/adlerqa/wardeniq/main/install.ps1 | iex"
```

**Windows (bring your own MongoDB):**
```powershell
New-Item -ItemType Directory -Force wardeniq | Out-Null
@'
MONGO_URI=mongodb+srv://USER:PASS@your-cluster.mongodb.net/?retryWrites=true&w=majority
ADMIN_EMAIL=you@company.com
GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
'@ | Set-Content -Path wardeniq\.env -Encoding ASCII
powershell -c "$env:WARDENIQ_MODE='byo'; irm https://raw.githubusercontent.com/adlerqa/wardeniq/main/install.ps1 | iex"
```

`$env:WARDENIQ_MODE='byo'` is required here: a piped install can't show the mode prompt
and otherwise defaults to the bundled stack, ignoring your `MONGO_URI`. The single-quoted
here-string (`@'…'@`) is important — it stops PowerShell from
expanding `$env:` or other `$` references inside your values. `-Encoding ASCII`
avoids the UTF-8 BOM that some tools mis-parse.

> **Watch out — don't pre-seed inside a `cd`'d folder.** The installer itself does
> `mkdir wardeniq && cd wardeniq`, so if you `cd wardeniq` first and then write
> `.env` there, the installer will create a nested `wardeniq/wardeniq/` and ignore
> your file. Either pre-seed into the subdir *from outside* (as shown above), or
> `cd wardeniq && cat > .env <<'EOF' ... EOF` and add `WARDENIQ_DIR=.` (macOS/Linux)
> before `bash` in the pipe.

#### 2) Edit `.env` after install, then restart

Skip pre-seeding, run the installer, then open `wardeniq/.env` in your editor and
apply with the command for **your install mode** (from the `wardeniq` folder):

```bash
cd wardeniq
docker compose -f docker-compose.app.yml up -d --no-build   # bring-your-own MongoDB
docker compose up -d --no-build                             # bundled all-in-one
```

Best when you already ran the installer and now want to change one or two values. To
*also* pull a newer image at the same time, add `--pull always` — see
[Updating to a new release](#updating-to-a-new-release).

#### 3) Multi-environment file (`--env-file`)

Keep `.env.dev`, `.env.staging`, `.env.prod` side-by-side and select per deploy:

```bash
docker compose --env-file .env.prod up -d
```

Same file format — Compose uses whichever file you point it at.

#### 4) Shell environment variables

For CI or one-off overrides, export variables in your shell first. Compose expands
`${VAR}` from the shell before falling back to `.env`:

```bash
export GEN_MODEL=qwen2.5:7b
docker compose up -d
```

On Windows PowerShell: `$env:GEN_MODEL = "qwen2.5:7b"; docker compose up -d`.

#### 5) Compose override file

Create `docker-compose.override.yml` next to the shipped Compose files with a
per-service `environment:` block — Compose auto-merges it on every `docker compose
up -d`, so you can layer per-environment settings without editing the shipped files
or `.env`.

#### 6) Docker/Kubernetes secrets

For production, don't put sensitive values (`APP_SECRET`, `GITHUB_TOKEN`, SMTP
credentials, API keys) in `.env` at all — mount them as Docker/K8s secrets, or
fetch them from a secret manager (Vault, AWS Secrets Manager, GCP Secret Manager)
at container start. `.env` is unencrypted plaintext on disk; secret managers give
you rotation and audit.

Start it:
```bash
cd wardeniq
docker compose -f docker-compose.app.yml up -d --no-build
```

The installer already pulled `adlerqa/wardeniq:latest`, so this starts from the
published image. The `--no-build` flag is a safety net: `docker-compose.app.yml`
also carries a `build:` section for contributors who have the source checked out,
and `--no-build` guarantees a no-source install never tries to build from a `./app`
directory that isn't there (it would fail with a clear error instead).

Open **http://localhost:8001** and sign in. `APP_SECRET` is generated automatically.

> **Using the bundled variant.** With `--bundled` (macOS/Linux) or
> `WARDENIQ_BUNDLED=1` (Windows) the installer starts the full stack for you — no
> separate `docker compose up -d` needed. First launch pulls a few GB (image +
> models) and takes a few minutes. See [Using the bundled
> Ollama](#using-the-bundled-ollama-local-models) for checking status and swapping
> models; see [Cloud / lightweight
> deployment](#cloud--lightweight-deployment-recommended-for-real-use) for why the
> bring-your-own path is preferred for real deployments.

**Day to day:** `docker compose -f docker-compose.app.yml up -d --no-build` / `down` to
start or stop — from that same `wardeniq` folder. (Keep `--no-build` on `up` since this
folder has no source to build.)

#### Updating to a new release

You **don't** re-run the installer. From the `wardeniq` folder, run a single command — your
normal start command with `--pull always` added, which fetches the newest image and
recreates the container in one step:

```bash
# bring-your-own MongoDB
docker compose -f docker-compose.app.yml up -d --no-build --pull always

# bundled all-in-one stack
docker compose up -d --no-build --pull always
```

`--pull always` grabs the newest image for the tag pinned in `.env` (`APP_IMAGE`, default
`adlerqa/wardeniq:latest`) and `up -d` recreates only the app container — your database and
data are untouched. This works because `latest` is a **moving tag** that every release
(`vX.Y.Z`) overwrites, so the command always gets the newest code — no `.env` edit, no
re-install. Prune old layers with `docker image prune -f`. To **pin** a specific build
instead, set `APP_IMAGE=adlerqa/wardeniq:1.2.0` in `.env`, then run the same command.

> Installs from before this change are pinned to `:beta` in their `.env`; switch them to
> the release channel by setting `APP_IMAGE=adlerqa/wardeniq:latest` once, then pull.

> **Maintainers:** built and pushed by `.github/workflows/docker-publish.yml`
> (`linux/amd64` + `linux/arm64`). Pushing a `vX.Y.Z` git tag publishes both
> `adlerqa/wardeniq:X.Y.Z` and `adlerqa/wardeniq:latest` (the channel users track), so a
> version release reaches everyone on `pull`; a manual run publishes a one-off `<tag>`.
> Needs `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN` repo secrets. Script source:
> [`install.sh`](../install.sh) / [`install.ps1`](../install.ps1).

---

## Switching databases

**Configuration → Database → Switch to this database** (admin only) copies your data to
another MongoDB-compatible database, checks the copy, and points wardenIQ at it. Your
current database is never modified, and wardenIQ keeps running on it until **you** restart,
so a failed or abandoned switch loses nothing.

**What it does, in order**

1. Checks the target: reachable, a replica set, and Vector Search actually works (a
   throwaway collection and indexes are created and removed, nothing of yours is touched).
   It also refuses a target that **is the database wardenIQ is already using** (however the
   address is spelled: `localhost`, `127.0.0.1`, a service name), because copying a database
   onto itself would erase it. Nothing is copied in that case.
2. Refuses to start while a GitHub/GitLab sync or any other job is running, or while
   another migration is running. The "wardenIQ is busy" prompt lets you **Start anyway**
   for a *best-effort* copy; a migration that is already running can never be overridden.
   While a migration runs, new jobs are refused ("a database migration is in progress").
3. Copies every collection (indexes are not copied; they are rebuilt on the next start).
4. **Verifies the copy.** For every collection it compares the number of documents copied
   with the target and with the source. If they differ, or the check cannot run, the job
   **fails** ("wardenIQ was NOT switched"), `.env` is left untouched and your current
   database is unchanged. Start the switch again, choosing to replace the data already copied.
5. Only after a passing check does it write `MONGO_URI` to `.env` and tell you to restart
   (see [Starting wardenIQ after the switch](#starting-wardeniq-after-the-switch) below).

**Retrying a failed switch.** **Jobs → Retry** on a failed migration runs the same checks
again (admin only, target re-validated, never the database wardenIQ is using, not allowed
while another migration or job is running). It keeps only the original target. It never
repeats an earlier "start anyway" **or** an earlier "replace existing data", because the
target may hold something else now: a target that already contains data is refused. To
replace data in a target, start the switch again from Configuration → Database, where you
are asked to confirm.

### Starting wardenIQ after the switch

The screen shows `docker compose up -d` as the command to finish switching. Run it from the
folder you installed wardenIQ in, in the form that matches your install:

```bash
docker compose -f docker-compose.app.yml up -d --no-build   # bring-your-own MongoDB install
docker compose up -d --no-build                             # bundled all-in-one install
```

These are the same start commands as under "Day to day" above. In a bring-your-own folder
there is no default Compose file, so the bare `docker compose up -d` fails with "no
configuration file provided".

**Limitations**

- It is a **best-effort snapshot taken while wardenIQ is idle**, not a point-in-time backup.
  Anything written to the old database after it was copied (and before you restart) stays
  only in the old database. A busy copy started with **Start anyway** reports any change it
  noticed as a warning instead of failing.
- Progress is recorded only in the **old** database. If wardenIQ is restarted in the middle
  of a copy, that progress is not visible from the new database and the copy cannot be
  resumed; start the switch again and choose to replace the data.
- Locking is per process, which is how wardenIQ ships (one app container).

### After the restart: verify the new database

Do this once, after the start command from [Starting wardenIQ after the switch](#starting-wardeniq-after-the-switch)
has finished and wardenIQ is reachable again.
Search indexes are built on the new database during start-up and can take a few minutes on a
large database.

1. Sign in as an **admin** and open `/api/db-status` on your wardenIQ address in the same
   browser (for example `http://localhost:8001/api/db-status`). It is a read-only page that
   returns JSON. It needs an admin session; API tokens cannot be used because they are never
   admin.
2. Check these fields:

   | Field | Healthy value |
   |---|---|
   | `boot.ready` (and `boot.stage`) | `true` (`"ready"`) |
   | `search_available` | `true` |
   | `indexes` | every value `true` |
   | `hosts`, `replica_set`, `db_name` | the new database |

   ```json
   "indexes": {
     "features":   {"vector_index": true},
     "test_steps": {"vector_index": true},
     "test_cases": {"vector_index": true, "text_index": true}
   }
   ```

   `indexes: true` means that index is **queryable**. `boot.ready` alone only means index
   creation was accepted. The Configuration → Database **Connection** row shows the same
   boot state.
3. If something is not ready:
   - `boot.stage` is `"indexing"` or an index shows `false`: wait a minute and reload. A
     bundled search engine is still syncing; `docker compose logs mongot` shows progress
     (`mongot-percona` on the Percona stack).
   - `boot.stage` is `"error"`: `boot.detail` says why (for example the database has no
     Vector Search, or your Atlas tier allows too few search indexes).
   - To go back, set `MONGO_URI` in `.env` to its previous value (or delete the line if you
     had none, on the bundled stack) and run the same start command again (same form as
     above); the old database
     was never changed. `./collect-logs.sh` gathers logs if you need help.

> **Limitation:** `/api/db-status` lists the indexes on `features`, `test_steps` and
> `test_cases` (4 of the 6 search indexes). The two chunk indexes (`feature_chunks`,
> `code_chunks`) are created in the same start-up step but are not listed there; if their
> creation failed, `boot.stage` is `"error"`.

---

## Bring your own LLM

The default provider is **Ollama** (`qwen2.5:3b` for generation, `nomic-embed-text`
for embeddings). Ollama is included and pre-pulled only in the **bundled** stack; in
the published-image (bring-your-own) flow it points at an Ollama you run yourself on
the host — or switch to a hosted provider, below. Either way, remember to set **both**
generation and embeddings. Under **Configuration → LLM** you can switch
generation/analysis to a hosted provider — **OpenAI, Anthropic (Claude), Google Gemini,
Mistral, Groq, DeepSeek, NVIDIA, a local llama.cpp server, AWS Bedrock, or any OpenAI-compatible endpoint** — by picking the provider,
entering a model name, and pasting an API key (encrypted at rest). A **test** button does a
live round-trip. Under **Configuration → Embeddings** you can move the embedding model to a
hosted provider too (OpenAI, Gemini, Voyage AI, Bedrock, or OpenAI-compatible) — then
re-embed so the vector index stays on one consistent model/dimension. Everything stays
on-prem unless you choose a hosted provider.

---

## Choosing a model

The model you pick changes three things, and they pull against each other.

- **Quality.** Models differ in how well they stay grounded in your documents, how often
  they copy the prompt's own examples instead of your requirements, and how often their
  output is malformed. wardenIQ filters generated candidates (copied examples, cases with
  no support in the source text, duplicates) and reports how many each filter rejected;
  the evaluation below measures exactly that.
- **Cost.** Hosted providers bill per token. A local Ollama model has no per-token cost
  but needs RAM and disk, and a larger one means a longer first download.
- **Speed.** A local model runs on your hardware, and on a CPU a single generation run can
  take many minutes. A hosted model is usually faster but depends on the network.

### Which model should I use?

Measured on one machine with one document (see [Limits of the current evidence](#limits-of-the-current-evidence)).
These are guidance, not guarantees.

| If you want... | Use | Why |
|---|---|---|
| To try wardenIQ, or the fastest local run | `qwen2.5:3b` (the bundled default) | Keeps about 27 test cases per run in about 6 minutes. About a quarter of what it writes is duplicates, and it covers fewer requirements than the 7B. |
| A balanced local model (recommended) | `qwen3:4b-instruct-2507-q4_K_M` | In a second, larger benchmark (four documents, five real pull requests, a 16 GB Mac, single runs) it had the fewest invented facts of the four models run through the app (4% of cases, against 18% for `qwen2.5:3b` and 24% for `qwen2.5:7b`), the best pull-request precision (0.89) and the quickest pull-request jobs (7 to 8 minutes). It is a 2.5 GB download. |
| More requirement coverage on one document | `qwen2.5:7b` | It had the highest requirement coverage in the first evaluation (one document, table below), but not in the second benchmark, where its pull-request jobs took longer and it invented more facts than `qwen3:4b-instruct`. It is no longer in the dropdown; a saved choice is kept. |
| To avoid | `llama3.2:3b`, `gemma3:4b` | `llama3.2:3b` copies the prompt's own examples and lost more than half of what it wrote. `gemma3:4b` wrote few cases and sometimes returned replies the pipeline could not parse. |

The smallest model that gave usable output in this evaluation is `qwen2.5:3b`. Hosted
providers (OpenAI, Anthropic, Bedrock) were **not** benchmarked, so this page makes no
claim about them. The bundled default is unchanged: the numbers show a trade-off
between speed and quality, not a clear reason to ship a larger download to everyone.

### Local models by memory

The model dropdown for Ollama is a short list of fast, small models, grouped by the memory a
computer needs to run them. "Memory" is system RAM, or GPU memory (VRAM) if you have a
discrete GPU. A model needs roughly its download size plus 2-3 GB for the context window and
the operating system. The same `ollama pull <model>` works on Windows, macOS and Linux.

| Memory | Model | Download | Licence | Evaluated |
|---|---|---|---|---|
| Up to 8 GB | `qwen2.5:3b` (default) | 1.9 GB | Qwen Research Licence (not Apache; read its terms before commercial use) | Yes |
| Up to 8 GB | `qwen3:4b-instruct-2507-q4_K_M` (recommended) | 2.5 GB | Apache 2.0 | Yes |
| 32 GB | `qwen3:30b-a3b-instruct-2507-q4_K_M` | 19 GB | Apache 2.0 | No |

The two rows marked "Yes" have been run through the evaluations. **The 30B model is a
suggestion chosen by size and licence, not a measured result**, so run the evaluation (see
[Running it yourself](#running-it-yourself)) before relying on it. It activates only about 3
billion parameters per token, but it still needs the memory to hold all 19 GB.

`qwen2.5:7b` and `granite3.3:8b` used to be listed under 16 GB. In the second benchmark (four
documents, five real pull requests, a 16 GB Mac, single runs) both took longer on pull-request
analysis than the 4B instruct model, without a clear quality gain: in the app `qwen2.5:7b` had 24% of its test cases
with an invented fact, and `granite3.3:8b` took 37 minutes to generate, wrote 30 empty template
cases out of 51 and had the weakest pull-request recall (0.42). They were removed from the
dropdown, so the 16 GB group is empty and is not shown. A model you chose earlier stays selected.

- **Models that think before answering are left out** (`gpt-oss`, `deepseek-r1`, and the larger
  `qwen3` models such as `qwen3:8b`). wardenIQ asks Ollama for strict JSON and does not switch the
  thinking off, so these are slow and their behaviour here is unknown.
- **A saved model that is not in the list is kept.** If you chose another model earlier (or typed
  one in), the dropdown shows it as the current setting instead of replacing it.
- **Docker on macOS has no GPU.** The bundled Ollama container runs on the CPU there. Run
  Ollama on your computer (the **Use Ollama on my computer** button) to use the Apple GPU.
  On Windows and Linux, GPU use in Docker needs extra setup; Ollama on your computer uses a
  supported NVIDIA, AMD or Apple GPU directly.
- **DeepSeek and NVIDIA are named providers** with a fixed endpoint and a short model list, so
  there is no URL to type: `deepseek-flash` (DeepSeek), and `nvidia/nemotron-3.5-lightning-30b-a3b`
  or `minimaxai/minimax-m3.1-flash` (NVIDIA, which also hosts MiniMax). Both need an API key. They
  have **not** been measured with wardenIQ, DeepSeek's and NVIDIA's free credits and limits are
  set by them and change, and NVIDIA's JSON mode is untested here. If a model id is wrong or
  retired, pressing Save shows the provider's error.
- **llama.cpp runs locally with no API key and without Ollama.** Choose **llama.cpp server** as the
  provider. The model list is the same three models as above, as Hugging Face GGUF repos (for example
  `unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M`). Start the server with the command wardenIQ shows under
  the box, which downloads the model on first start, then press Save:

  ```bash
  llama-server -hf unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M --port 8080 -c 8192
  ```

  Install llama.cpp from [github.com/ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp)
  (`brew install llama.cpp` on macOS). Add `--host 0.0.0.0` on Linux so the wardenIQ container can
  reach it. wardenIQ runs in Docker, so the default address is `http://host.docker.internal:8080`
  (change it in **Endpoint URL**). A llama.cpp server answers with the one model it was started
  with, so the dropdown tells you which command to run. **Docker Model Runner** (Docker Desktop)
  is also llama.cpp underneath: pull a model with `docker model pull`, then use
  `http://model-runner.docker.internal/engines` as the endpoint and type the model's name through
  **Other OpenAI-compatible server**. Not measured with wardenIQ yet.
- **Other servers need no API key either.** The advanced **Other OpenAI-compatible server** option
  also works with the key left blank (for LM Studio, vLLM and similar).

#### Results

Apple M4, 16 GB RAM, native Ollama 0.31.1 (Metal), seed 42, 3 repeats per model, run on
2026-11-04 from commit `c2fe90e`. Every repeat completed (no timeouts or HTTP errors), so each
row is a valid baseline. Values are the mean over the 3 repeats. The result files are in
[`docs/eval-results/`](eval-results/).

| | `qwen2.5:3b` | `llama3.2:3b` | `gemma3:4b` | `qwen2.5:7b` |
|---|---|---|---|---|
| Cases written by the model | 38 | 30 | 15 | 32 |
| Cases kept after filtering | 27 | 11 | 15 | 27 |
| Rejected by the filters | 27% | 62% | 0% | 15% |
| Copied the prompt's examples | 0% | 16% | 0% | 0% |
| Requirement coverage (keyword heuristic) | 55% | 48% | 67% | 85% |
| Replies the pipeline could not parse, per run | 0 | 0 | 1.7 | 0 |
| Pipeline time per run | 5.9 min | 6.7 min | 5.2 min | 11.5 min |
| Decode speed | 37 tok/s | 35 tok/s | 32 tok/s | 19 tok/s |

How to read it: "kept" is what ended up in the database after the duplicate, copied-example and
no-source filters. `gemma3:4b` shows 0% rejected because it wrote very little, not because it
wrote well. Coverage is a keyword match against hand-labelled requirements; it shows that some
case mentions a requirement's key terms, not that the case is correct.

### What the evaluation measures

`scripts/eval_generation.py` runs the real generation pipeline on one fixed document and
records what the pipeline itself reports:

- candidates **generated**, **persisted** and **rejected**, and why: a copy of the prompt's
  own example (`exemplar-copy`), prompt scaffolding (`hybrid-scaffold`), no support in the
  source text (`no-source-grounding`), or a duplicate. Rates are against the candidates the
  model produced *before* filtering.
- how many grounded entities, APIs and UI components survived the grounding pass (read from
  the pipeline's progress message, so it is blank if that wording changes);
- the pipeline's own requirement-gap list, plus a **keyword heuristic** for requirement
  coverage against hand-labelled requirements in `tests/eval/generation_fixture.py`. The
  heuristic only shows that some case mentions a requirement's key terms; it does not judge
  whether the case is correct;
- every model call, classified as `ok`, `length_limited` (the reply was cut off at the output
  cap), `timeout`, `http_error`, `parse_error` or `other`, with its duration and, where the
  server reports them, token counts and decode speed.

Each run records the model and its digest, the git commit, a hash of the corpus and of the
labels, the seed, the call timeout and the hardware, so a result can be reproduced and
interpreted later.

### Timeouts and incomplete runs

**Automation coverage review.** When a test repo is scanned, the configured LLM reads candidate
tests' code to decide whether they verify each case. Two settings bound that work so a scan
never stalls on a slow model; cases not reached are shown as "not checked" and are not counted:

| Variable | Default | What it does |
|---|---|---|
| `AUTOMATION_VERIFY_BUDGET_SECONDS` | `900` | Total time for one scan's review calls. `0` turns the review off (candidates are listed as "not checked"). |
| `AUTOMATION_VERIFY_CALL_TIMEOUT_SECONDS` | `180` | Timeout for a single review call (never retried). |

By default the pipeline gives each model call 180 to 300 seconds. A CPU-only model decodes
at roughly 10 to 15 tokens per second, and a single-slot Ollama queues the pipeline's
parallel workers behind each other, so on CPU a call can be cut off before the model
finishes. When that happens a whole category of tests is silently not generated, and the
counts and rates then describe the timeout, not the model.

> **CPU-only machines.** Set `LLM_TIMEOUT_SECONDS` in `.env` (for example
> `LLM_TIMEOUT_SECONDS=1800`) and restart. It replaces the timeout of every LLM call the
> app makes, so a slow but working local model is no longer cut off. Unset, the built-in
> defaults above apply. A smaller or faster model also helps; see
> [Which model should I use?](#which-model-should-i-use).
>
> The same setting also covers the embedding calls. To give embeddings a different limit, set
> `EMBED_TIMEOUT_SECONDS` (see the table below). Before, embeddings had a fixed 2-minute limit,
> so a CPU-only machine whose first embedding call took longer failed when creating a feature,
> whatever was set. With Docker Compose, both settings are passed from `.env` to the container.
>
> The same timeout also applies to the active provider check used by **Configuration →
> Save/Test**. If the endpoint is unreachable rather than refusing the connection, that
> check can wait for the full configured timeout.

- **In the benchmark, `--call-timeout` is the setting to use.** `--call-timeout SECONDS`
  replaces the timeout of every model call in the runner's own client only, and takes
  precedence over `LLM_TIMEOUT_SECONDS`. It is recorded in the result. Without it the
  pipeline's own timeouts apply (`LLM_TIMEOUT_SECONDS` if set, otherwise the built-in
  defaults), which is useful for seeing what a first run on that hardware looks like, but is
  not a model comparison. On CPU-only hardware start with something like
  `--call-timeout 1800`.
- **Runaway generations and the output cap.** A model that falls into a repetition loop can
  keep generating until the client times out: in one observed run a 3B call generated roughly
  20,000 tokens in 30 minutes, where every other call stopped at about 5,400 tokens or fewer.
  A longer timeout cannot fix that. The pipeline asks for a limit on every call (3,000 to
  10,000 tokens), and the application now sends a limit that a caller chose to Ollama as
  `num_predict`, as the Anthropic and Bedrock paths always did. A call that chose no limit
  (for example the code generator behind *Start Developing*) is still unbounded, and
  OpenAI-compatible providers are unchanged. A reply cut off at its limit is usually salvaged:
  the entries completed before the cut are kept, and the log says that the limit was hit. The
  Mind Map reviewer's limit is `MINDMAP_REVIEW_MAX_TOKENS` (default 2000); raise it if reviews
  are being cut off. The runner's own client sends the same limit:
  `--max-output-tokens pipeline` (the default) sends each call's own limit, `N` sends one fixed
  cap on every call, and `none` sends no cap, which is how the application behaved before it
  enforced limits. The mode and the tokens are recorded in the result.
- **A reply cut off at the cap is reported, never `ok`.** Ollama says so with
  `done_reason: length`, and the call is recorded as `length_limited`. Truncated JSON can
  still parse, so it is classified by how it ended, not by whether it parses. It is the
  model's own output: it does not make a repeat incomplete, but it is counted and listed in
  the repeat's notes.
- **A repeat is complete only if no call hit an infrastructure failure** (a timeout, an HTTP
  error such as the model server being killed, or another error). A reply the pipeline
  cannot parse (`parse_error`) or that was cut off at the cap (`length_limited`) is the
  model's own output and does not make a repeat incomplete; leaving such repeats out would
  flatter the model.
- **A baseline needs every requested repeat to complete.** `aggregate.valid_baseline` is
  true only when all requested repeats ran and all are complete, and the runner exits with
  status 0 only then. If any repeat is incomplete, failed or never ran, there is no valid
  baseline: `metrics` is empty, and the statistics of the repeats that did complete appear
  only under `provisional_metrics`, for reference.
- **Incomplete repeats stay in the result file as diagnostics** (`incomplete_diagnostics`)
  and never enter any statistics. If none is complete, the result says there is no valid
  baseline.
- **Results affected by timeouts or resource exhaustion are diagnostic, not model-quality
  evidence.** Do not compare models using them.
- **Runtime is hardware-specific.** Wall-clock time includes queueing and any timeout waits,
  so it is not model speed. Use the recorded decode speed (`tokens_per_second`) for that, and
  quote it together with the hardware.
- The result file is rewritten after every repeat, so a crash or an interrupted run keeps the
  repeats that finished (`status` is `in_progress`, `aborted` or `finished`).

### Limits of the current evidence

- **One document.** The corpus is `examples/sample-prd.md`, a simple password-reset PRD. It
  is an initial fixed corpus, not a representative benchmark, and says nothing about other
  kinds of documents.
- **One machine, three repeats.** All four models ran on the same Apple M4 with 16 GB RAM, three
  repeats each. The spread between repeats is in the result files; some differences between
  models (for example the two 3B-class models on coverage) are within that spread.
- **Non-determinism.** Runs send a seed to Ollama and are repeated, but model output still
  varies. Treat the numbers as descriptions of those repeats on that machine.
- **Hardware.** Speed depends heavily on the machine and on how Ollama runs (for example in
  Docker on CPU versus natively).
- **The ingest summary.** The app asks the model under test to write the feature summary at
  ingest, so that summary is part of what each model is judged on.
- **Search backend.** The runner uses a plain MongoDB, so retrieval uses the app's exact
  fallback rather than the bundled stack's vector search.
- **Cost.** Token counts are recorded, but a local model has no per-token cost, and no
  hosted model has been run.

### Running it yourself

The runner never touches your wardenIQ settings or database. Each repeat uses its own
throwaway `wardeniq_eval_*` database and drops it afterwards. It only uses a local Ollama,
reads no API keys, and never downloads a model.

It needs only two things: a running Ollama with the model and the embedding model already
pulled, and a MongoDB it may create throwaway databases on. It does not need the wardenIQ
app or the bundled database stack. On a laptop, Ollama in Docker shares the Docker VM's
memory (often 8 GB) with every other container; if the model server is killed for lack of
memory mid-run, the repeat is reported incomplete. For a baseline, stop the containers you do
not need (`docker stop <name>` or `docker compose stop <service>`) and start them again
afterwards. Do **not** use `docker compose down -v`, which deletes your data.

```bash
# a disposable MongoDB for the runner to create throwaway databases on
docker run -d --rm --name wardeniq-eval-mongo -p 127.0.0.1:27099:27017 mongo:7

ollama pull <model>          # the runner will not do this for you

python scripts/eval_generation.py --model <model> --repeats 3 --call-timeout 1800 \
  --mongo-uri 'mongodb://127.0.0.1:27099/?directConnection=true' \
  --out docs/eval-results/generation-<model>.json
```

Exit status 0 means a valid baseline (every requested repeat finished and was complete); 1
means at least one repeat failed, was incomplete or did not run (the file is still written);
2 means bad options or a failed pre-flight check, and nothing was run. Check
`aggregate.valid_baseline` and `aggregate.statement` in the result before using it, and read
`aggregate.notes` for any replies that stopped at the output cap.

---

## Roles & access

Passwordless email-OTP sign-in with signed, HTTP-only cookie sessions and three
server-enforced roles:

- **Viewer** — read-only.
- **Editor** — create / edit / generate.
- **Admin** — everything, plus **Users** and **Configuration**.

The first admin is seeded from `ADMIN_EMAIL`, or the first person to request a code
becomes admin. Admins invite others under **Users**.

---

---

## Configuration (`.env`)

Most things are configurable **in the app** (Configuration screen); `.env` covers
startup and secrets.

| Var | Default | Purpose |
|---|---|---|
| `APP_SECRET` | `change-me-in-production` | Signs sessions/OTPs **and** encrypts stored secrets. **Change it.** |
| `APP_ENV` | `development` | Set `production` to enforce hard startup gates (strong secret, `COOKIE_SECURE=true`, SMTP configured) and hide API docs |
| `SESSION_SECRET` / `ENCRYPTION_KEY` | _(empty)_ | Optional: split `APP_SECRET`'s two roles. Blank = both fall back to `APP_SECRET` |
| `GEN_MODEL` | `qwen2.5:3b` | Ollama generation model (swap in a bigger/hosted model for quality) |
| `EMBED_MODEL` / `EMBED_DIM` | `nomic-embed-text` / `768` | Embedding model + dimensions |
| `LLM_TIMEOUT_SECONDS` | _(unset = built-in per-call defaults)_ | Timeout in seconds for every LLM call, on every provider. Unset, each call keeps its built-in default: 180 to 300 s for test generation, 300 s for Ollama and 120 s for hosted providers elsewhere. AWS Bedrock is the exception: unset, it keeps the AWS SDK's own 60 s connect/read timeout, and the SDK retries a timed-out call (up to 5 attempts in total), so a Bedrock call can wait several times the timeout. Set one value to replace all of them. On CPU-only machines raise it (for example `1800`); see [Timeouts and incomplete runs](#timeouts-and-incomplete-runs) |
| `EMBED_TIMEOUT_SECONDS` | _(unset = `LLM_TIMEOUT_SECONDS` if set, otherwise 120)_ | Timeout in seconds for one embedding call (Ollama, OpenAI-compatible providers and Voyage; AWS Bedrock keeps the AWS SDK's own timeout). It used to be a fixed 120 s that no setting changed. Unset, `LLM_TIMEOUT_SECONDS` applies if you set it, so on a slow CPU one setting is enough; set this to give embeddings a different limit. When a call is cut off, creating a feature answers HTTP 504 with a message that names this setting, instead of a bare 500 |
| `GITHUB_TOKEN` | _(empty)_ | Fine-grained PAT (PR + contents read); also settable in-app |
| `GITLAB_BASE_URL` | `https://gitlab.com` | Point at a self-hosted GitLab instance (e.g. `https://gitlab.example.com`). Repo URLs, the API, and generated blob/commit links all follow this |
| `POLL_INTERVAL_SECONDS` | `1800` | How often watched repos are polled for new PRs/commits (30 min). Seed default only — also settable live in **Configuration → Sync & polling**, which overrides this |
| `WEBHOOK_SECRET` | _(empty)_ | Required only if you expose the Jira/GitHub webhook receiver |
| `LOG_LEVEL` | `INFO` | Backend log verbosity (`DEBUG`/`INFO`/`WARNING`/`ERROR`). Raise it to `DEBUG` for per-request retrieval detail when troubleshooting; lower it to `WARNING` to quiet routine progress output |
| `GEN_TOTAL` | `16` | Baseline test-case count at "Standard" depth |
| `ADMIN_EMAIL` | _(empty)_ | Seeds the first admin; if blank, the first code-requester becomes admin |
| `ADMIN_PASSWORD` | _(empty)_ | Bootstrap password for the local `admin` login (the installer prompts for it). Set ⇒ replaces the `admin123` default. Blank ⇒ `admin123` with forced change on first login |
| `COOKIE_SECURE` | `false` | Set `true` when serving over HTTPS |
| `SESSION_TTL_SECONDS` / `OTP_TTL_SECONDS` | `604800` / `600` | Session lifetime (7 d) / code lifetime (10 min) |
| `OTP_DEV_CODES` | `false` | Demo/evaluation only: without SMTP, log **and** show every sign-in code on the sign-in screen. Ignored when `APP_ENV=production`. Off ⇒ only the bootstrap admin's code is printed to the server log |
| `AUTH_MAX_FAILURES_PER_ACCOUNT` / `AUTH_MAX_FAILURES_PER_IP` | `10` / `50` | Failed sign-in / code / reset attempts allowed per account and per client IP within `AUTH_FAILURE_WINDOW_SECONDS` before a lockout |
| `AUTH_FAILURE_WINDOW_SECONDS` / `AUTH_LOCKOUT_SECONDS` | `900` / `900` | Failure-counting window and lockout duration (seconds) |
| `RESET_CODE_MAX_PER_WINDOW` | `3` | Password-reset codes emailed to one account per `OTP_WINDOW_SECONDS` |
| `MAX_UPLOAD_MB` | `25` | Largest accepted upload per file (HTTP 413 beyond); all files in one request together may total 4x this |
| `MAX_ARCHIVE_UNCOMPRESSED_MB` | `200` | `.docx`/`.xlsx` uploads whose unpacked size (or compression ratio) exceeds this are rejected before parsing |
| `MAX_REPO_ARCHIVE_MB` | `500` | Largest repository archive downloaded for scans/analysis (streamed to a temporary file) |
| `TRUSTED_PROXIES` | _(empty)_ | Comma-separated reverse-proxy IPs/CIDRs whose `X-Forwarded-For` is trusted for client-IP rate limiting. Blank ⇒ the header is ignored, so behind a reverse proxy every user shares the proxy's address and one client's 50 failed attempts can lock sign-in for everyone: set this to the proxy's address when you run one |
| `MONGO_URI` | _(empty = bundled DB)_ | Bring your own MongoDB; also settable in-app |
| `MONGO_IMAGE` / `MONGOT_IMAGE` | pinned | Override the bundled MongoDB / mongot images. Bundled MongoDB must be **8.1+** because `config/mongod.conf` enables `useGrpcForSearch` for mongot's gRPC transport |
| `APP_IMAGE` | `adlerqa/wardeniq:latest` _(set by the installer; empty = build from source)_ | Which published image tag to run. `latest` tracks every release; pin e.g. `adlerqa/wardeniq:0.2.0` to freeze a version |

### Accuracy & verification knobs

These control how much wardenIQ trusts its own LLM verdicts. Defaults are safe; raise the
strictness when a verdict is going in front of someone who will act on it.

| Var | Default | Purpose |
|---|---|---|
| `COVERAGE_REVIEW_THRESHOLD` | `0.7` | Coverage verdicts at or below this confidence are flagged **needs review** in the result instead of being trusted outright. Raise it to send more borderline verdicts to a human |
| `PR_SEMANTIC_MAPPING` | `on` | A PR with no epic key and no match tag is matched to a feature by embedding similarity (title, body and changed file paths against the project's feature documents). The result is stored on the PR as a **suggestion** with its method, score and margin over the runner-up; the PR stays unmapped for coverage. `off` skips it (and its one embedding call per unmapped PR) |
| `PR_SEMANTIC_FLOOR` | `0.85` | Minimum similarity (mongot's `(1 + cosine) / 2` scale) for a semantic suggestion. Calibrated on a small synthetic set with `nomic-embed-text` (clear PRs scored 0.86-0.94, vague or off-topic ones at most 0.83); **other embedding models score on different ranges, so retune it if you change the embedding model** |
| `PR_SEMANTIC_MARGIN` | `0.05` | The best feature must lead the runner-up by at least this much, otherwise the PR is ambiguous and gets no suggestion |
| `PR_SEMANTIC_COUNTS_TOWARD_COVERAGE` | `false` | Keep it `false` unless you want fuzzy matches in your numbers: with the default, an epic key, ticket or match tag are the only things that map a PR for coverage, so existing figures do not change. `true` lets a semantic match map the PR with method `semantic` and the similarity as its confidence |
| `MINDMAP_SAMPLES` | `1` | How many independent passes the Mind Map reviewer makes per batch. `2`+ keeps a `covered` verdict **only when every pass agrees**, cutting hallucination variance - at N x the tokens |
| `WARDENIQ_REUSE_SIM_API` | `0.35` | Token-similarity floor for reusing an existing **API** test case (applied after method/endpoint/scenario must already match exactly) |
| `WARDENIQ_REUSE_SIM_GENERAL` | `0.65` | Same floor for non-API cases. **Not empirically calibrated** - see the measured trade-off in `tests/eval/dataset.py` (`KNOWN_LIMITATION_PAIRS`) before changing it |
| `NUMPY_FALLBACK_MAX_DOCS` | `20000` | Above this many cases, the in-memory exact-search fallback is skipped when vector search is down. Runs affected by this now carry an explicit `dedup_degraded` warning rather than looking clean |
| `MINDMAP_EXCERPT_PER_CHARS` | `4000` | Characters of a single source chunk shown to the reviewer. Chunks are whole function bodies, so a low value cuts them mid-function — the previous fixed 900 showed only 27% of a typical controller and produced false `uncovered` verdicts on endpoints that demonstrably exist |
| `MINDMAP_EXCERPT_TOTAL_CHARS` | _(derived)_ | Total code budget per review call. Left unset it is derived from the model's real context window, so the prompt cannot overflow. Set it only to override that calculation |
| `MINDMAP_EXCERPT_TOTAL_CHARS_HOSTED` | `60000` | Code budget when a hosted provider is configured (100k+ contexts, so far more source fits than a local model allows) |
| `MINDMAP_REVIEW_MAX_TOKENS` | `2000` | Output tokens reserved for the reviewer's reply. Every token reserved here is one fewer available for source code; the old 4000 crowded out the code it was meant to judge |
| `OLLAMA_MAX_NUM_CTX` | `8192` | Hard ceiling on the context requested from a local Ollama model. Raising it on a machine with spare RAM **automatically widens the code window** (the excerpt budget is derived from it), which is the single biggest lever on Mind Map accuracy for local models |

| `OLLAMA_AUTO_NUM_CTX_MAX` | `16384` | A call whose prompt does not fit in `OLLAMA_MAX_NUM_CTX` is given a larger window, in steps of 4096 tokens, up to this limit, instead of being refused by Ollama ("request exceeds the available context size"). Calls that fit keep their window. `0` turns it off |
| `TESTGEN_CODE_API_LIMIT` | `12` | Most endpoints taken from the code index for a feature whose documents write none out (see [Jira](jira.md)). `0` turns the lookup off |
| `TESTGEN_WORKER_CONCURRENCY` | `1` for a local Ollama model, `3` for hosted providers | Test-generation calls sent at once (1 to 6). A local Ollama answers one request at a time unless it was started with `OLLAMA_NUM_PARALLEL` above 1, so extra calls only wait in its queue and can hit the call timeout. Raise it only for an Ollama server set up to run several requests at once |
| `MINDMAP_MAX_FILE_KB` | `1024` | Largest source file the code index reads, in KB. Files are read whole up to it. A larger file is left out and listed on the job under `skipped_too_large`. Files over 40 KB that are generated or minified (a generator header such as `Code generated ... DO NOT EDIT`, a name such as `.min.js` or `.g.dart`, or very long lines) are left out and listed under `skipped_generated`. Changing it rebuilds the index on the next run |
| `MINDMAP_MAX_TOTAL_MB` | `500` | Most source text the code index reads from one repository, in MB. Reading stops there and the job shows `total_capped_at_bytes`. It guards the worker's memory against a monorepo with vendored sources; a typical app is well under 100 MB |
| `MINDMAP_MAX_WINDOWS` | `0` _(unlimited)_ | Safety valve on the exhaustive sweep. `0` reads the **entire** retrieved corpus, however many windows that takes. Set a number only if you need to bound cost |
| `MINDMAP_BATCH_SIZE` | `10` | Test cases judged per call. Lower it to give each case more of the model's attention |
