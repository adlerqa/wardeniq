# Local models on wardenIQ: a measured comparison (e-commerce benchmark)

Status: results of 2026-11-26 and 2026-12-02, every number comes from a result file in `docs/eval-results/`.
Single runs (n=1) unless a row says otherwise; see "What these numbers do not tell you".

## What was measured

wardenIQ has four AI functions. Each was run with each local model on the same inputs and scored against an answer key
written before the runs:

| Function | What the model does | How it was scored |
|---|---|---|
| Test-case generation | Writes test cases from four product documents (PRD, API spec, returns policy, UX notes; 15,354 words) | A deterministic checker finds invented endpoints, wrong status codes, invented roles and invented numbers; 211 requirement labels measure coverage; traps (superseded rules) |
| PR gap analysis | Says which test cases a pull request implements | Five real pull requests (#1 to #5) on a private GitHub repo against 41 golden cases with a known answer |
| Mind Map (code coverage) | Says, per test case, whether the code covers it (covered, partial, uncovered) | The same 41 cases against a 30-file repo with a known answer per case; includes traps (a lying docstring, code that is never called) |
| Code Analysis (change impact) | Which test cases a code change affects | Mostly deterministic matching inside the app; the model decides only the remainder, so only its own flags are scored |

Machine: Mac mini M4, 16 GB, Ollama 0.31.1 (Metal), wardenIQ 0.3.0. One model at a time, no other work running.

Two kinds of runs:

1. **Real wardenIQ app** (the UI and its API): qwen2.5:3b, qwen2.5:7b, qwen3:4b-instruct-2507, granite3.3:8b. This is what a user gets.
2. **Offline harness** (calls the same pipeline functions without the UI): ten models, used as a cross-check and for models the UI does not offer (gemma3:4b, llama3.2:3b, qwen3:4b, qwen3.5:9b, gemma4:e4b, ministral-3:8b), plus one partial run (gemma4:12b, PR gap analysis only, see below). The harness scored better than the real app for the same model (qwen2.5:7b: PR precision 0.90 in the harness, 0.73 in the app), so compare rows only within one table.

## Results: real app

| Model | Generation min | Cases kept | Invented facts (cases) | Clean cases | Requirements covered |
|---|---|---|---|---|---|
| qwen2.5:3b | 27.0 | 50 | 9 (18%) | 32 (64%) | 15% |
| qwen2.5:7b | 30.2 | 38 | 9 (24%) | 18 (47%) | 16% |
| qwen3:4b-instruct-2507 | 29.1 | 49 | 2 (4%) | 32 (65%) | 19% |
| granite3.3:8b | 36.8 | 51 | 4 (8%) | 18 (35%) | 11% |

| Model | PR job min (5 at once) | PR precision | PR recall | False claims | Mind Map min | Mind Map exact | Covered precision | Covered recall | False "covered" |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:3b | about 21 | 0.78 | 0.58 | 2 | 11.0 | 22% | 0.40 | 0.08 | 3 |
| qwen2.5:7b | 11 to 12 | 0.73 | 0.67 | 3 | 16.3 | 22% | 0.45 | 0.21 | 6 |
| qwen3:4b-instruct-2507 | 7.3 to 7.7 | 0.89 | 0.67 | 1 | 32.5 | 32% | 0.50 | 0.17 | 4 |
| granite3.3:8b | 31.4 to 32.5 | 0.71 | 0.42 | 2 | 47.7 | 41% | 0.56 | 0.21 | 4 |

Change impact in the app took 19 to 43 seconds for every model, because the matching is deterministic. Only
granite flagged a golden case itself (one, and it was wrong). The model-judged part therefore did not separate the models.

### Hand check of the generation runs

Every case the checker flagged with a hard flag was read against the documents
(`docs/eval-results/hand-verification-app-runs.md`): 23 of 24 were genuine invented facts (3b 9/9, 7b 9/9, instruct 2/2,
granite 3/4). Typical inventions: `POST /returns/{return_id}` (only GET exists), status 201 for calls that answer 200,
the role "host", a "409 or 500" outcome the spec never gives. Cases the checker did not flag were not each read, so the
invented-facts column is a floor.

Separate from invention is emptiness: 30 of granite's 51 cases are the same template ("Given valid authentication... the
request can be executed"), 14 of qwen3:4b-instruct's 49 and 12 of qwen2.5:7b's 38. Those cannot be wrong, and they test nothing. The
Clean column counts cases with no flag of any kind. It is the fairer measure of usefulness.

## Results: offline harness (same pipeline, ten models)

Generation (one seed, 4 documents):

| Model | Minutes | Tokens/s | Cases kept | Invented facts | Clean | Requirements covered |
|---|---|---|---|---|---|---|
| gemma3:4b | 22.1 | 29.8 | 51 | 6 (12%) | 73% | 16% |
| granite3.3:8b | 54.3 | 15.5 | 48 | 7 (15%) | 69% | 21% |
| llama3.2:3b | 19.2 | 34.4 | 39 | 8 (21%) | 67% | 14% |
| qwen2.5:3b | 17.1 | 35.1 | 39 | 8 (21%) | 36% | 13% |
| qwen2.5:7b | 32.4 | 18.2 | 47 | 4 (9%) | 77% | 19% |
| qwen3:4b-instruct-2507 (4 calls refused, see below) | 35.4 | 26.1 | 58 | 1 (2%) | 84% | 24% |
| qwen3:4b, thinking off | 30.2 | 26.0 | 53 | 1 (2%) | 87% | 24% |
| gemma4:e4b, thinking off | 33.2 | 22.8 | 51 | 0 (0%) | 78% | 24% |
| qwen3.5:9b, thinking off | 53.6 | 15.9 | 47 | 2 (4%) | 83% | 31% |
| ministral-3:8b | 49.1 | 15.2 | 46 | 5 (11%) | 65% | 24% |
| qwen3:4b, thinking on (default) | failed: the model's answer was not valid JSON after 2 tries | | | | | |

The qwen3:4b-instruct-2507 generation row is not a valid baseline. In both runs (2026-11-26, 15:10 and 19:10) the same 4 calls
were refused by Ollama with HTTP 400 and the rest ran. The Ollama log gives the cause: the harness runs the model with an
8,192-token context window, and this model turns the 37,646-character prompt into 9,597 tokens (the 42,073-character one is
longer still), so Ollama answers "request exceeds the available context size". Two calls were refused, each tried twice. The row therefore
misses the cases those calls would have produced, and its 84% clean share and 2% invented facts cannot be compared with
other rows. The first run is kept as `...-m4-incomplete.json`, the rerun as `...-m4.json` (also flagged incomplete in the file).
The real app has the same limit. A rerun in the app on 2026-12-02 (qwen3:4b-instruct, the four ShopLane documents, the app's
default settings) finished with 50 cases, but Ollama refused 4 calls with HTTP 400 "request (9910 tokens) exceeds the available
context size (8192 tokens)", two calls each tried twice, in the second layer of generation. That layer produced 7 end-to-end,
0 edge and 12 business cases, so the app lost cases silently and still reported success. The same run also lost 27 call
attempts to the app's 3-minute timeout (15 first attempts and 12 retries; Ollama logged 17 HTTP 500s after exactly 3m0s)
while the app sent several calls at once. The cause is queueing, not memory. The app's generation step runs 3 worker
threads (`TESTGEN_WORKER_CONCURRENCY`, default 3), each call with a 180 s timeout that starts when the request is sent. This
Ollama runs one request at a time (`OLLAMA_NUM_PARALLEL:1` in its log), so the second and third calls wait for the first.
We checked it directly: one 600-token call took 22 s warm, and three sent together finished after 22, 44 and 66 s. The
successful calls in the app run show the same staircase (1m16s, 1m29s, 1m41s, 1m55s, 2m14s, 2m31s, 2m52s, 2m56s), and the
calls at the back of the line crossed 180 s.

A fix test on 2026-12-03 (same documents and model, app container run with `TESTGEN_WORKER_CONCURRENCY=1` and
`OLLAMA_MAX_NUM_CTX=12288`, then put back) confirmed the queueing explanation: timed-out attempts fell from 27 to 1, and the
first layer produced 52 API tests and 16 UI validations instead of 30 and 10 (57 cases persisted instead of 50, about 39
minutes). It did not fix the window. Ollama still loaded the model with 8,192 tokens and refused 4 calls (prompts of 10,478
and 9,867 tokens), and the second layer again produced 0 edge cases. The reason is in `LLM._raw_chat`: the window is
`min(num_ctx or 8192, OLLAMA_MAX_NUM_CTX)`, and the generation calls pass the default 8192, so the environment variable can
only lower it. Fixing the window needs a code change in how the calls ask for context, not a setting.

A third run on 2026-12-03 used an app image built with that change (PR #326, branch `fix/ollama-generation-queue-and-window`: the
window grows in 4096-token steps up to 16,384 when a prompt does not fit, and a local Ollama gets one generation call at
a time). Same documents and model, no settings changed. All 20 `/api/chat` calls returned HTTP 200: no refused calls, no
timeouts. The window grew to 12,288 for the two oversized second-layer prompts (about 34,400 and 41,800 characters). The
job finished in 35 minutes with 68 API tests and 10 UI validations in the first layer, 7 end-to-end, 4 edge and 23
business tests in the second, and 59 cases saved (61 generated, 2 dropped by the filter). It is a single run, and we did
not score these 59 cases for invented facts, so their quality is not measured; this run shows that the app no longer
loses calls, not that the cases are better. The app-run row for
this model (29 min, 4% invented, 65% clean) is therefore also a run that lost some calls, and it should not be read as a
complete result. The other three app rows ran the same way (3 worker threads, 180 s timeouts) and may have lost calls too;
their logs no longer exist, so that is unchecked. The offline generation runs also used 3 worker threads, but every one
was started with a 3600 s call timeout (`call_timeout_seconds` in each result file), so queued calls waited rather than
timed out, and their minutes include some waiting.

PR gap analysis, five real PRs:

| Model | Seconds | Precision | Recall | False claims |
|---|---|---|---|---|
| qwen3:4b-instruct-2507 | 104 | 1.00 | 0.75 | 0 |
| granite3.3:8b | 218 | 0.91 | 0.83 | 1 |
| qwen2.5:3b | 67 | 0.90 | 0.75 | 1 |
| qwen2.5:7b | 129 | 0.90 | 0.75 | 1 |
| gemma3:4b | 157 | 0.89 | 0.67 | 1 |
| llama3.2:3b | 106 | 0.50 | 0.08 | 1 |
| qwen3:4b, thinking off | 99 | 0.79 | 0.92 | 3 |
| gemma4:e4b, thinking off | 121 | 0.91 | 0.83 | 1 |
| ministral-3:8b | 276 | 0.91 | 0.83 | 1 |
| qwen3.5:9b, thinking off | 278 | 0.75 | 0.50 | 2 |
| gemma4:12b, thinking off (this step only, see below) | 249 | 1.00 | 0.92 | 0 |
| qwen3:4b, thinking on | 1562 | 1.00 | 0.42 | 0 |

Mind Map and change impact (the harness runs the model on all remaining uncertain cases, so impact is model-judged here):

| Model | Mind Map s | Exact | Covered precision | Covered recall | False covered | Impact s | Impact precision | Impact recall | False alarms |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b | 409 | 37% | 0.55 | 0.25 | 5 | 152 | 0.64 | 0.64 | 4 |
| qwen3:4b-instruct-2507 | 478 | 37% | 0.60 | 0.25 | 4 | 166 | 0.36 | 0.82 | 16 |
| granite3.3:8b | 807 | 39% | 0.67 | 0.25 | 3 | 219 | 0.50 | 0.73 | 8 |
| qwen2.5:3b | 246 | 24% | 0.33 | 0.08 | 4 | 145 | 0.12 | 0.45 | 36 |
| llama3.2:3b | 216 | 20% | 0.40 | 0.17 | 6 | 111 | 0.15 | 0.64 | 40 |
| gemma3:4b | 446 | 20% | 0.50 | 0.08 | 2 | 334 | 0.06 | 0.91 | 160 |
| qwen3:4b, thinking off | 208 | 27% | 0.67 | 0.08 | 1 | 373 | 0.06 | 0.73 | 118 |
| gemma4:e4b, thinking off | 846 | 27% | 0.67 | 0.08 | 1 | 166 | 0.29 | 0.64 | 17 |
| ministral-3:8b | 772 | 37% | 0.50 | 0.25 | 6 | 289 | 0.47 | 0.73 | 9 |
| qwen3.5:9b, thinking off | 1965 | 17% | 0.00 | 0.00 | 2 | 346 | 0.27 | 0.55 | 16 |
| qwen3:4b, thinking on | 3179 | 17% | none | 0.00 | 0 | 1936 | 1.00 | 0.18 | 0 |

### gemma4:12b: not suitable for a 16 GB Mac

gemma4:12b (8.0 GB download) finished PR gap analysis (the best PR row, precision 1.00 and recall 0.92, 249 s, no
false claims). During the next step, Mind Map, its memory use pushed the Mac into heavy swapping and filled the disk
(swap full at 12 of 12 GB, 0 GB free), and the run was stopped by hand. It has no Mind Map, impact or generation result.
The PR row is real, but a model that cannot finish the other three functions on this hardware is not a 16 GB model.

### Thinking mode (qwen3:4b)

With thinking off, qwen3:4b is a different model in practice: generation in 30.2 minutes with 1 of 53 cases invented and
87% clean (the best generation row in the harness, and a valid run), Mind Map in 208 s. Its weak points are PR gap
analysis (3 false claims) and impact in the harness (precision 0.06, 118 false alarms).

Three of the new models, qwen3.5:9b, gemma4:e4b and gemma4:12b, also think by default (each answered a one-line test
question with a reasoning trace), so they were run with thinking off, as the file names say. qwen3:4b-instruct-2507 lists
a "thinking" capability in Ollama but answers directly. **wardenIQ does not currently send any thinking setting to
Ollama** (the application code has no such parameter), so in the real app these models would think, and the 11 to 16 times
slowdown measured for qwen3:4b should be expected. The thinking-off rows above are what the models do if the app is
changed to turn thinking off; they are not what the app does today.

Same PR task, same model: thinking on 1141 to 1562 s (about 19 to 26 minutes), precision 1.00, recall 0.42, no false
claims; thinking off 99 s, precision 0.79, recall 0.92, 3 false claims. Thinking is 11 to 16 times slower, makes the
model cautious (it misses cases, it invents nothing), and on test-case generation it failed outright. Mind Map with
thinking on took 53 minutes and claimed nothing as covered (covered recall 0.00). Not usable at this size and hardware.

## What the data says

- **Invented facts.** Every model invents. In the real app the share of cases with a hard invented fact went from 4% (qwen3:4b-instruct) to 24% (qwen2.5:7b). The inventions are of one kind: plausible API details that the documents do not give. Reading each flagged case confirmed 23 of 24. gemma4:e4b had no flagged case in the harness, but reading 6 of its API-related cases found one invented behaviour (it says `POST /api/v2/orders` rejects a quantity of 11 with 422, while the quantity limit belongs to the cart and order placement takes no quantity), which the checker cannot see. A flagged count of 0 is a floor, not a clean bill.
- **Bigger is not better here.** qwen2.5:7b was not better than qwen2.5:3b in the real app on PR precision (0.73 vs 0.78) and it had more invented-fact cases (its recall was higher, 0.67 vs 0.58). granite3.3:8b (the largest) was slowest, produced the most empty template cases and the weakest PR recall in the app, but the best Mind Map accuracy (41% exact).
- **Best balance on this Mac: qwen3:4b-instruct-2507.** The fewest invented facts, a high share of clean cases, the best PR precision in both tables, and PR jobs in under 8 minutes. Its Mind Map was slower in the app (32.5 minutes).
- **PR gap analysis is the strongest function.** Eight of the eleven full offline rows have precision of 0.89 or more. The weak rows are llama3.2:3b (recall 0.08), qwen3:4b with thinking off (3 false claims) and qwen3.5:9b (precision 0.75, recall 0.50).
- **Mind Map is weak for every model.** Exact status is 17% to 41%. The covered recall never passes 0.25: models say "partial" or "uncovered" for code that does implement the case. The bigger danger is false "covered": in all four real-app runs and in seven of the eleven offline runs, GC-28 (a function whose docstring promises something the code does not do) was marked covered. The four offline runs that got GC-28 right (qwen3:4b with thinking on and off, gemma4:e4b, qwen3.5:9b) are the ones that mark almost everything uncovered (covered recall 0.00 to 0.08), so none of them shows that a small model can see this trap and still recognise real coverage.
- **Change impact was not a model comparison in the app.** The deterministic matching did the work (19 to 43 seconds). In the offline harness, where the model judges every uncertain case, precision went from 0.06 (gemma3:4b, 160 false alarms) to 0.64 (qwen2.5:7b).
- **Speed on a 16 GB Mac.** 3 to 4 billion parameter models write the 4-document generation in about 17 to 35 minutes; 7 to 9 billion in 30 to 55 minutes. PR gap analysis for five PRs is 1 to 5 minutes offline (thinking off) and 7 to 32 minutes in the app (five jobs share one model). Mind Map plus impact took about 11 minutes for qwen3:4b-instruct and 33 minutes for qwen3.5:9b.

## Suggested use (this data only)

| Use | Model | Why |
|---|---|---|
| Default on a 16 GB laptop | qwen3:4b-instruct-2507 | fewest invented facts, best PR precision, fastest app PR jobs |
| When quality matters more than waiting | qwen2.5:7b (impact in the offline run was the best), granite3.3:8b for Mind Map accuracy | each wins one function; both are slow and both invent or pad |
| Worth a closer look | gemma4:e4b (6.6 GB) | no flagged invented facts, PR 0.91 / 0.83, but it needs thinking turned off, which wardenIQ cannot do today, and it was not run in the real app |
| Not recommended | llama3.2:3b (PR recall 0.08), gemma3:4b (impact 160 false alarms), qwen3:4b with thinking on (11 to 16 times slower; generation failed), qwen3.5:9b (weakest PR and Mind Map, slowest of the new models), ministral-3:8b (49 minutes, 11% invented, 6 false covered), gemma4:12b (does not fit 16 GB) | |

Every output of every model still needs a human review: the best model still produced invented facts.

## What these numbers do not tell you

- **Single runs.** Each cell is one run. Differences of a few cases are inside run-to-run noise (the repeats planned for the GPU pod were not run).
- **One Mac.** All speeds are for a Mac mini M4 with 16 GB. Windows and Linux laptops with other chips and GPUs will differ.
- **One corpus.** An e-commerce checkout spec and a Python repo of 30 files. A different product may rank models differently.
- **App vs harness.** The harness scores better than the real app for the same model. Use the app table for "what a user gets".
- **Impact scoring.** In the app, only model-flagged cases are scored, because the branch holds 15 commits where the key covers 9.
- **Hallucination is a floor.** The checker finds invented endpoints, statuses, roles and numbers. It does not find a plausible but wrong business rule.
- **Not run:** the large models planned for a rented GPU (gemma4:26b, gpt-oss:20b, qwen3:30b-a3b-instruct, qwen3.8:27b) and the repeats. The scripts are in `scripts/runpod/`. lfm3:1.7b could not be tested: Ollama 0.31.1 refuses it ("requires a newer version"), and updating Ollama would have changed the runtime under every other number.
- **Output cap.** In the new generation runs, 9 to 12 model calls per run stopped at the output cap (for example 10 of 20 for gemma4:e4b). The runs completed and are valid, but some replies were cut short.
- **Thinking off is a harness setting.** See the thinking-mode section.
- **Shared test case.** One case existed in two of the app features (deduplication); it does not change the conclusions.

## Reproducing

- Inputs: `examples/ecommerce-benchmark/` (documents and the 30-file repo), `tests/eval/ecommerce_*.py` (keys and checker).
- Offline harness: `scripts/eval_generation.py`, `eval_pr_coverage.py`, `eval_code_analysis.py` (`--think default|off|low|medium|high`).
- Real app: `scripts/score_app_run.py` scores one model's run; `scripts/summarize_app_runs.py` and `scripts/summarize_ecommerce_results.py` print the tables above.
- Raw results: `docs/eval-results/`.
