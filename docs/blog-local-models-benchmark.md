# Ten local models on a Mac mini, and two bugs in our own app

wardenIQ can run entirely on your own machine, so no data leaves it. The question we kept getting was which local model to pick. We didn't have a good answer, so we measured one.

We ran each model on the same real task, scored the output against an answer key written before the runs, and read the suspicious results by hand. Some of what we found is not flattering to the models, and some of it isn't flattering to us.

## The short version

- On a 16 GB Mac, **qwen3:4b-instruct-2507** was the best choice. It invented the fewest facts in the real app (4% of its test cases), had the best pull-request precision, and ran the fastest PR jobs. Three newer models we added later (gemma4:e4b, ministral-3:8b, qwen3.5:9b) did not clearly beat it.
- **Every model invented facts.** Review everything a model writes.
- **A bigger model was not a better model.** The 7B and 8B models were slower at pull-request analysis and not clearly more accurate than the 4B one.
- **Thinking mode is not usable at this size.** It was 11 to 16 times slower, and on test-case generation it failed.
- **The benchmark found two bugs in wardenIQ itself.** With a local model, the app sent three generation calls at once to an Ollama that answers one at a time, so the last ones timed out. It also refused prompts longer than 8,192 tokens, which quietly dropped the edge cases. We fixed both and reran: every call succeeded and the edge cases came back.

## What we tested

wardenIQ has four AI functions. We scored each one separately.

| Function | What the model does | How we scored it |
|---|---|---|
| Test-case generation | Writes test cases from four product documents (PRD, API spec, returns policy, UX notes; about 15,000 words) | A checker finds invented endpoints, wrong status codes, invented roles and invented numbers |
| PR gap analysis | Says which test cases a pull request implements | Five real pull requests against 41 cases with a known answer |
| Mind Map (code coverage) | Says whether the code covers each test case | The same 41 cases against a 30-file repo, with traps built in: a docstring that promises something the code doesn't do, and code that is never called |
| Code Analysis (change impact) | Says which test cases a code change affects | Mostly deterministic matching, so we only scored what the model itself decided |

The product is a made-up e-commerce checkout. The documents and the answer key are ours, so nothing is memorised from training data.

**Setup:** Mac mini M4 with 16 GB, Ollama 0.31.1, wardenIQ 0.3.0, one model at a time, nothing else running. Four models went through the real wardenIQ app. Ten went through a script that calls the same pipeline: those four plus six more. A last model, gemma4:12b, got only a partial run (more on that below). Everything here ran on this one Mac. We did not test rented GPUs.

## Results in the real app

This is what a user gets.

| Model | Generation time | Cases with an invented fact | Clean cases | PR precision | PR recall | Mind Map exact |
|---|---|---|---|---|---|---|
| qwen2.5:3b | 27 min | 18% | 64% | 0.78 | 0.58 | 22% |
| qwen2.5:7b | 30 min | 24% | 47% | 0.73 | 0.67 | 22% |
| **qwen3:4b-instruct-2507** | 29 min | **4%** | 65% | **0.89** | 0.67 | 32% |
| granite3.3:8b | 37 min | 8% | 35% | 0.71 | 0.42 | 41% |

PR jobs (five at once) took 7 to 8 minutes for qwen3:4b-instruct, 11 to 12 for qwen2.5:7b, about 21 for qwen2.5:3b and 31 to 33 for granite3.3:8b. The Mind Map took 11 to 48 minutes depending on the model.

"Clean" means no flag of any kind. It matters because a low invention rate can hide a different problem. granite3.3:8b invented few facts, but 30 of its 51 cases were the same empty template ("Given valid authentication... the request can be executed"). Those can't be wrong, and they test nothing.

Change impact took 19 to 43 seconds for every model, because the app's deterministic matching does the work. That function did not separate the models.

**A caution about this table.** These four runs sent three generation calls at once, and some calls timed out or were refused (see "Two bugs we found"). We confirmed that for qwen3:4b-instruct, whose app run lost about two dozen call attempts. The logs for the other three runs no longer exist, so we can't say how many calls each of them lost. Read this table as what the app did, and use the offline tables below to compare the models themselves.

## What the models got wrong

We read every case the checker flagged against the documents. 23 of 24 were real inventions, not checker mistakes, and they are always the same kind of error: plausible details the documents never gave.

- A `POST /returns/{return_id}` endpoint, when only `GET` exists.
- Status 201 for calls that answer 200.
- A user role called "host", when the product has customers, guests and support agents.
- An expected "409 or 500" that the spec never states.

The Mind Map trap deserves its own paragraph. One function's docstring promises behaviour the code doesn't implement. **All four models in the real app marked that case as covered, and so did seven of the eleven offline runs.** The four runs that got it right are the ones that call almost everything uncovered, so none of them showed it can see the trap and still recognise real coverage. If you use the Mind Map, the danger isn't a missed case. It's a confident wrong "covered".

## Offline results across ten models

The script let us include models the UI doesn't offer. It scored better than the real app for the same model, so compare rows only within one table.

| Model | Generation | Invented facts | PR time | PR precision / recall | Mind Map time | Mind Map exact |
|---|---|---|---|---|---|---|
| qwen2.5:3b | 17 min | 21% | 67 s | 0.90 / 0.75 | 246 s | 24% |
| llama3.2:3b | 19 min | 21% | 106 s | 0.50 / 0.08 | 216 s | 20% |
| gemma3:4b | 22 min | 12% | 157 s | 0.89 / 0.67 | 446 s | 20% |
| qwen3:4b, thinking off | 30 min | 2% (1 of 53) | 99 s | 0.79 / 0.92 | 208 s | 27% |
| qwen2.5:7b | 32 min | 9% | 129 s | 0.90 / 0.75 | 409 s | 37% |
| gemma4:e4b, thinking off | 33 min | 0% (0 of 51) | 121 s | 0.91 / 0.83 | 846 s | 27% |
| **qwen3:4b-instruct-2507** | not valid (calls refused) | not valid | 104 s | **1.00** / 0.75 | 478 s | 37% |
| ministral-3:8b | 49 min | 11% | 276 s | 0.91 / 0.83 | 772 s | 37% |
| qwen3.5:9b, thinking off | 54 min | 4% | 278 s | 0.75 / 0.50 | 1,965 s | 17% |
| granite3.3:8b | 54 min | 15% | 218 s | 0.91 / 0.83 | 807 s | 39% |

Speed and quality rarely came together. The fastest models (qwen2.5:3b and llama3.2:3b) invented the most facts, and the slowest (qwen3.5:9b, granite3.3:8b and ministral-3:8b) weren't the most accurate. The best balance sat in the middle, with the 4B models.

- **Generation:** gemma4:e4b flagged no invented facts. A count of zero is a floor, though: reading six of its cases, we found one invented behaviour the checker can't see.
- **PR gap analysis:** this was the strongest function overall. qwen3:4b-instruct reached precision 1.00 and recall 0.75. llama3.2:3b was unusable (recall 0.08) and qwen3.5:9b was weak.
- **Change impact (here the model judges every uncertain case):** precision ran from 0.64 for qwen2.5:7b down to 0.06 for gemma3:4b, which raised 160 false alarms.
- **Mind Map:** exact status stayed between 17% and 39% for every model. None of them is good at this yet.
- **gemma4:12b:** its PR analysis was the best we saw (1.00 precision, 0.92 recall, no false claims). During the Mind Map step it pushed the Mac into heavy swapping and filled the disk, and we stopped the run. A model that can't finish the other functions isn't a 16 GB model.

### Thinking mode

On the same PR task, qwen3:4b with thinking on took 19 to 26 minutes against 99 seconds with it off. It became cautious: precision 1.00, recall 0.42. On test-case generation it failed outright, and its Mind Map claimed nothing as covered. At this size and hardware, leave thinking off.

Three of the newer models (qwen3.5:9b, gemma4:e4b and gemma4:12b) think by default, so we ran them with thinking off. **wardenIQ doesn't currently turn thinking off for Ollama models**, so in the app they would think, and we'd expect the same large slowdown. Those rows show what the models can do if the app changes, not what it does today.

## Two bugs we found

We reran the app with qwen3:4b-instruct to find out why its offline generation row was incomplete. The log showed two separate problems.

**Refused prompts.** wardenIQ asks a local Ollama model for an 8,192-token window. This model needs more than that for the second generation layer (prompts of 9,867 to 10,478 tokens), and Ollama answers "request exceeds the available context size". The call fails twice and its output is lost. In our run that layer produced no edge cases, and the job still reported success.

**Timeouts from queueing.** The app sent three generation calls at once, each with a 3-minute timeout that starts when the request is sent. A local Ollama answers one request at a time by default, so the second and third calls waited in its queue. We measured it: one call took 22 seconds, and three sent together finished after 22, 44 and 66. In the app run, 27 call attempts timed out.

We tested the fixes one at a time:

| Run (qwen3:4b-instruct, same documents) | Refused calls | Timed-out attempts | Cases saved | Edge cases |
|---|---|---|---|---|
| Original app | 4 | 27 | 50 | 0 |
| One call at a time, window setting raised | 4 | 1 | 57 | 0 |
| Both fixed in the code | **0** | **0** | **59** | **4** |

Raising the window through its setting did nothing. The app's calls asked for a fixed 8,192, and the setting could only lower it. What worked was a code change: a local Ollama now runs one generation call at a time (hosted providers keep three), and the window grows in 4,096-token steps, up to 16,384, only for a prompt that doesn't fit. Prompts that fit keep their old window. In the final run all 20 model calls succeeded and the job took 35 minutes.

One caveat: we didn't score those 59 cases for invented facts. The run shows the app no longer loses calls. It doesn't show the cases are better.

## What we'd use

| Use | Model | Why |
|---|---|---|
| Best choice on a 16 GB laptop | qwen3:4b-instruct-2507 | Fewest invented facts, best PR precision, fastest PR jobs |
| Fastest and smallest | qwen2.5:3b | Quick and light, but 18% of its cases had an invented fact |
| Worth a closer look | gemma4:e4b | No flagged invented facts and PR 0.91 / 0.83 in 6.6 GB, but it needs thinking off, which wardenIQ can't do yet, and we didn't run it in the app |
| Dropped | qwen2.5:7b, granite3.3:8b | Slower PR jobs, no clear quality gain. qwen2.5:7b won change impact offline and granite3.3:8b won Mind Map accuracy (41%, still weak), but granite also wrote 30 empty template cases out of 51 |
| Avoid | llama3.2:3b, qwen3:4b with thinking on, qwen3.5:9b, ministral-3:8b, gemma3:4b for change impact | Recall 0.08, 11 to 16 times slower, weakest PR and Mind Map results, 49 minutes with 11% invented, 160 false alarms |
| Too big for 16 GB | gemma4:12b | The best PR results we saw, but the Mind Map run exhausted the Mac's memory and disk |

## What we're changing in wardenIQ

The measurements decide the model list in wardenIQ's settings. For Ollama, and the same models for llama.cpp:

| Model | What we're doing | Why |
|---|---|---|
| qwen3:4b-instruct-2507 (2.5 GB) | Keep, mark **recommended** | Best balance in the real app |
| qwen2.5:3b (1.9 GB) | Keep as the built-in default, label it "fastest, invents more details" | Smallest and fastest |
| qwen3:30b-a3b-instruct (19 GB) | Keep in the 32 GB group, label it "not yet measured by us" | We didn't test it |
| qwen2.5:7b, granite3.3:8b | Remove from the dropdown | Slower, no clear gain. A model someone saved earlier stays selected |
| gemma4:e4b, qwen3.5:9b, ministral-3:8b, gemma4:12b, gemma3:4b, llama3.2:3b | Don't add | See the table above |
| Local generation calls | One at a time for a local Ollama, three for hosted providers | The queueing bug. `TESTGEN_WORKER_CONCURRENCY` overrides it for an Ollama set up to run several requests at once |
| Context window | Grow in 4,096-token steps up to 16,384 when a prompt doesn't fit | The refused-prompt bug. `OLLAMA_AUTO_NUM_CTX_MAX` sets the limit, and 0 turns it off |

The built-in default stays qwen2.5:3b for now. With the two fixes qwen3:4b-instruct completes a full run in the app, but that is one run, so we'll revisit the default once more people have used it.

We didn't test the hosted providers in wardenIQ's list (OpenAI, Anthropic, Gemini and others), so we make no claim about them.

## What these numbers don't tell you

- **Single runs.** Each cell is one run. A difference of a few cases is inside the noise.
- **One Mac, one product.** A Windows or Linux machine with a GPU will be faster, and a different product may rank the models differently.
- **A floor on invention.** The checker finds invented endpoints, statuses, roles and numbers. It can't find a plausible business rule that is simply wrong.
- **Lost calls in the app rows.** The four app rows ran before the fixes, so some of their calls were lost. We confirmed it for qwen3:4b-instruct only. Its offline generation row is invalid for the same reason, because the script has the same 8,192-token window. The other offline generation runs also sent three calls at once, but with a one-hour timeout per call, so queued calls waited instead of failing. Their timings include some waiting, and the models are still comparable with each other.
- **One run after the fix.** The corrected app run (59 cases, no lost calls) is a single run for one model. We didn't rerun the other three models in the app afterwards.
- **Not run:** larger models on a rented GPU (gemma4:26b, gpt-oss:20b, qwen3:30b-a3b and others), repeat runs, and lfm3:1.7b, which Ollama 0.31.1 refuses and which we didn't update for, because that would have changed every other number.

## Reproduce it

The documents, the 30-file repo, the answer keys and the scripts are in the repository: https://github.com/adlerqa/wardeniq. The raw result files are in `docs/eval-results/`, and the full tables are in `docs/model-benchmark-ecommerce.md`.

If you run this on another machine, we'd like your numbers. Open an issue or a PR with your result file.
