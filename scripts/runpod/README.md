   # Running the benchmark models on a RunPod GPU

wardenIQ is not installed on the pod. The pod only runs Ollama. The benchmark scripts, the
frozen documents, the test MongoDB and the scoring all stay on your Mac and talk to the pod's
Ollama through an SSH tunnel (nothing is exposed to the internet).

## Before the clock starts
1. `wardeniq-eval-mongo` is up (`docker ps | grep wardeniq-eval-mongo`). The Mac can keep running its own
   benchmark at the same time: the pod does not load the Mac (only a light SSH tunnel), so the Mac speed
   numbers stay clean. The Mac queue repeats are NOT run on the Mac when a pod is used (step 4 below).
2. RunPod console > Settings > SSH Public Keys: add your public key (`~/.ssh/<key>.pub`).

## Creating the pod with only an API key (no console login)
`bash scripts/runpod/pod.sh` does it; the key stays in YOUR terminal (read from RUNPOD_API_KEY, sent to curl on a
private file descriptor, never printed or saved). Steps: `read -rs RUNPOD_API_KEY && export RUNPOD_API_KEY`, then
`bash scripts/runpod/pod.sh price`, `... create ~/.ssh/KEY.pub` (shows price, asks y/N), `... status` (prints SSH
host and port), and at the end `... terminate`. Only the PUBLIC key is sent to the pod.

## Pod settings (you create it in the console)
- GPU: L40S (48 GB). Template: RunPod PyTorch (it has SSH). Container disk: 150 GB.
- Expose TCP port 22 (the console shows the SSH host and port once it is running).
- Billing runs until you TERMINATE the pod, not just stop it.

## Models (1 hour, in this order; stop rule: terminate at the hour whatever has finished)
Downloads from the Ollama registry (checked 2026-12-01): 8.0, 18.6, 18.7, 13.8 and 17.7 GB, 76.8 GB together, so the
container disk is 150 GB (the small repeat models add about 22 GB).
1. `gemma4:12b` (8.0 GB; the only new model that could join the 16 GB group; about 12 min, estimate)
2. `qwen3:30b-a3b-instruct-2507-q4_K_M` (18.6 GB; the model wardenIQ already lists for 32 GB and never measured, so this
   is the baseline for that group; mixture-of-experts, about 10 min, estimate; an instruct model, no `@think`)
3. `gemma4:26b` (18.7 GB; mixture-of-experts, about 10 min, estimate)
4. `gpt-oss:20b@low` (13.8 GB; a reasoning model, about 10 min)
5. `qwen3.8:27b@off` last (17.7 GB; dense, about 30 min; reasoning on by default, so `@off`; if short on time run
   generation and PR coverage only)
The estimates add up to about 72 minutes, so item 5 is the one that gets cut at the hour.
Append `@off`, `@low` ... to a model name to pass `--think` (recorded in the result and in the file name).

## Steps
1. On the pod (over SSH): `bash pod_setup.sh`  (installs Ollama, pulls the models in parallel).
   Copy `scripts/runpod/pod_setup.sh` to the pod with `scp -P PORT ... root@HOST:/workspace/`.
2. On the Mac, terminal 1: `bash scripts/runpod/tunnel.sh HOST PORT ~/.ssh/<key>` (stays open).
3. On the Mac, terminal 2: check, then run:
   `bash scripts/runpod/run_models.sh --check gemma4:12b qwen3:30b-a3b-instruct-2507-q4_K_M gemma4:26b gpt-oss:20b@low qwen3.8:27b@off`
   `bash scripts/runpod/run_models.sh gemma4:12b qwen3:30b-a3b-instruct-2507-q4_K_M gemma4:26b gpt-oss:20b@low qwen3.8:27b@off`
   (Think settings: the Mac thinking test is queued behind the UI runs, so the pod does not wait for it: gpt-oss:20b@low and qwen3.8:27b@off as written above. The result files record the setting. Tags checked against the Ollama registry on 2026-11-26: the four original tags exist; the qwen3:30b tag is the one wardenIQ already lists.)
4. Quality repeats of the Mac models (seeds 43 and 44, PR gap analysis and Mind Map + impact) in the same
   hour, while the big models are not running, or after them if time remains:
   `bash scripts/runpod/run_repeats.sh qwen2.5:3b qwen2.5:7b gemma3:4b llama3.2:3b qwen3:4b-instruct-2507-q4_K_M granite3.3:8b qwen3:4b`
   (pull the small models on the pod first: `pod_setup.sh` takes model names as arguments.) Files are named
   `*-l40s-repeats.json`; speeds in them are GPU speeds, only the quality numbers are comparable to the Mac.
5. When the log says ALL DONE, terminate the pod in the console.

Results land in `docs/eval-results/*-l40s.json`. Verification happens on the Mac afterwards.
