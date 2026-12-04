#!/usr/bin/env bash
# Same as pod.sh, but for RunPod's REST API v2 (https://api.runpod.io/v2), which is the current API.
# Use this one when pod.sh says the key was not accepted: a key made without GraphQL access is rejected
# by pod.sh with an empty error, while the REST API v2 may accept it. Both need a key with access to Pods.
#
#   read -rs "RUNPOD_API_KEY?Paste the RunPod key, then press Enter: "; echo; export RUNPOD_API_KEY
#   bash scripts/runpod/pod2.sh price                      # L40S price per hour (read-only)
#   bash scripts/runpod/pod2.sh create ~/.ssh/KEY.pub      # shows the price, asks y/N, then deploys
#   bash scripts/runpod/pod2.sh status                     # waits for SSH, prints host and port
#   bash scripts/runpod/pod2.sh terminate                  # ends billing
#
# The key is read from RUNPOD_API_KEY, sent to curl through a private file descriptor, never printed,
# never saved. Only the PUBLIC key (.pub) is sent to the pod.
set -u -o pipefail
cd "$(dirname "$0")"
BASE="https://api.runpod.io/v2"
GPU="${GPU:-NVIDIA L40S}"
IMAGE="${IMAGE:-runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04}"
DISK_GB="${DISK_GB:-150}"
STATE=.pod-id

[ -n "${RUNPOD_API_KEY:-}" ] || { echo "RUNPOD_API_KEY is not set (see the top of this file)"; exit 1; }

# api METHOD PATH [JSON_BODY]  -> prints the body, then a last line "HTTP <code>"
api() {
  local method=$1 path=$2 body=${3:-}
  if [ -n "$body" ]; then
    printf '%s' "$body" | curl -sS -m 60 -X "$method" -K <(printf 'header = "Authorization: Bearer %s"\n' "$RUNPOD_API_KEY") \
      -H 'Content-Type: application/json' --data-binary @- -w '\nHTTP %{http_code}' "$BASE$path"
  else
    curl -sS -m 60 -X "$method" -K <(printf 'header = "Authorization: Bearer %s"\n' "$RUNPOD_API_KEY") \
      -w '\nHTTP %{http_code}' "$BASE$path"
  fi
}
# fail_msg: explain a non-2xx answer in plain words (the answer never contains the key)
explain() {  # $1 = full answer incl. last line HTTP code
  local code body; code=${1##*HTTP }; body=${1%$'\n'HTTP *}
  case "$code" in
    401) echo "RunPod says 401: the key is not valid (wrong, deleted or expired).";;
    403) echo "RunPod says 403: the key is valid but has no permission for this action. Ask for a key with access to Pods (and the GPU catalog).";;
    429) echo "RunPod says 429: too many requests, wait a minute.";;
    000) echo "no answer from api.runpod.io (network problem on this Mac)";;
    *)   echo "RunPod answered HTTP $code: ${body:0:300}";;
  esac
}
ok() { case "${1##*HTTP }" in 2??) return 0;; *) return 1;; esac; }
jbody() { printf '%s' "${1%$'\n'HTTP *}"; }

price() {
  local enc a; enc=$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$GPU")
  a=$(api GET "/catalog/gpus/$enc")
  ok "$a" || { explain "$a"; return 1; }
  jbody "$a" | python3 -c '
import json, sys
g = json.load(sys.stdin); p = g.get("price") or {}
print("%s, %s GB: secure $%s per hour, community $%s per hour; availability %s" % (g.get("name"), g.get("memory"), p.get("secure"), p.get("community"), g.get("availability")))'
}

create() {
  local pub="${1:-}"
  [ -n "$pub" ] && [ -f "$pub" ] || { echo "give the path of your PUBLIC key file, e.g. ~/.ssh/id_ed25519_personal.pub"; exit 2; }
  case "$pub" in *.pub) ;; *) echo "that is not a .pub file; send only the public key"; exit 2;; esac
  [ -f "$STATE" ] && { echo "a pod was already created by this script ($(cat $STATE)). Run status, or terminate it first."; exit 1; }
  price || exit 1
  printf 'Create ONE %s pod (secure cloud, %s GB disk) and start billing? [y/N] ' "$GPU" "$DISK_GB"
  read -r ans; [ "$ans" = y ] || { echo "cancelled, nothing was created"; exit 0; }
  local body a
  body=$(python3 - "$pub" "$GPU" "$IMAGE" "$DISK_GB" <<'PY'
import json, sys
pub, gpu, image, disk = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
key = open(pub).read().strip()
print(json.dumps({"name": "wardeniq-bench", "image": image, "cloud": "SECURE",
                  "gpu": {"id": gpu, "count": 1, "minRamPerGpu": 32, "minVcpuCountPerGpu": 4},
                  "disk": disk, "ports": ["22/tcp"], "startSsh": True,
                  "env": {"PUBLIC_KEY": key, "SSH_PUBLIC_KEY": key}}))
PY
)
  a=$(api POST /pods "$body")
  ok "$a" || { explain "$a"; exit 1; }
  jbody "$a" | python3 -c '
import json, sys
p = json.load(sys.stdin)
open(".pod-id", "w").write(p["id"])
print("created pod", p["id"], "status", p.get("status"), "at $%s per hour. Billing has started." % p.get("cost"))'
  echo "next: bash scripts/runpod/pod2.sh status"
}

status() {
  [ -f "$STATE" ] || { echo "no pod created by this script"; exit 1; }
  local id a; id=$(cat "$STATE")
  for i in $(seq 1 60); do
    a=$(api GET "/pods/$id")
    ok "$a" || { explain "$a"; exit 1; }
    if jbody "$a" | python3 -c '
import json, sys
p = json.load(sys.stdin); d = (p.get("ssh") or {}).get("direct")
if p.get("status") == "RUNNING" and d:
    print("READY host=%s port=%s user=%s cost_per_hr=%s" % (d.get("host"), d.get("port"), d.get("username"), p.get("cost"))); sys.exit(0)
print("WAIT status=%s" % p.get("status")); sys.exit(1)'; then exit 0; fi
    sleep 10
  done
  echo "not ready after 10 minutes; check the pod in the console"; exit 1
}

terminate() {
  [ -f "$STATE" ] || { echo "no pod created by this script"; exit 1; }
  local id a; id=$(cat "$STATE")
  printf 'Terminate pod %s (billing stops, its disk is deleted)? [y/N] ' "$id"
  read -r ans; [ "$ans" = y ] || { echo "cancelled"; exit 0; }
  a=$(api DELETE "/pods/$id")
  ok "$a" && { echo terminated; rm -f "$STATE"; } || explain "$a"
}

case "${1:-}" in
  price) price;;
  create) shift; create "$@";;
  status) status;;
  terminate) terminate;;
  *) sed -n 2,14p "$0"; exit 2;;
esac
