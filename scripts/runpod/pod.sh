#!/usr/bin/env bash
# Create, inspect and TERMINATE the benchmark pod with a RunPod API key, without the console.
# The key is read from the environment variable RUNPOD_API_KEY and is never printed, never put on a
# command line and never written to a file (it goes to curl on stdin). Run this yourself in your own
# terminal so the key stays with you:
#
#   read -rs RUNPOD_API_KEY && export RUNPOD_API_KEY      # paste the key, press Enter (nothing is shown)
#   bash scripts/runpod/pod.sh price                       # what an L40S costs per hour right now
#   bash scripts/runpod/pod.sh create ~/.ssh/KEY.pub       # shows the price, asks y/N, then deploys
#   bash scripts/runpod/pod.sh status                      # waits until SSH is up, prints host and port
#   bash scripts/runpod/pod.sh terminate                   # ends billing (do this when the run is done)
#
# Public key: only the PUBLIC key (.pub) is sent to the pod (as SSH_PUBLIC_KEY). Never give a private key.
set -u -o pipefail
cd "$(dirname "$0")"
API="https://api.runpod.io/graphql"
GPU="${GPU:-NVIDIA L40S}"
IMAGE="${IMAGE:-runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04}"
DISK_GB="${DISK_GB:-150}"
STATE=.pod-id        # the id of the pod this script created (so terminate cannot hit another pod)

[ -n "${RUNPOD_API_KEY:-}" ] || { echo "RUNPOD_API_KEY is not set (see the top of this file)"; exit 1; }

gql() {  # $1 = GraphQL query text; prints the JSON answer. The key goes to curl through a private
         # file descriptor (a process substitution), never on a command line.
  python3 -c 'import json,sys; print(json.dumps({"query": sys.argv[1]}))' "$1" \
    | curl -sS -m 60 -K <(printf 'header = "Authorization: Bearer %s"\n' "$RUNPOD_API_KEY") \
        -H 'Content-Type: application/json' --data-binary @- "$API"
}

pyj() { python3 -c "$1"; }

price() {
  local out; out=$(gql "query { gpuTypes(input: {id: \"$GPU\"}) { id displayName memoryInGb lowestPrice(input: {gpuCount: 1}) { uninterruptablePrice stockStatus } } }")
  printf '%s' "$out" | pyj '
import json, sys
d = json.load(sys.stdin)
if "data" not in d and not d.get("errors"): print("RunPod did not accept the request (wrong key, or the key lacks permission):", str(d)[:200]); sys.exit(2)
if d.get("errors"): print("RunPod answered with an error:", d["errors"][0].get("message")); sys.exit(1)
g = d["data"]["gpuTypes"][0]; lp = g["lowestPrice"]
print("%s, %s GB: $%s per hour on-demand, stock: %s" % (g["displayName"], g["memoryInGb"], lp["uninterruptablePrice"], lp.get("stockStatus")))
print("PRICE=%s" % lp["uninterruptablePrice"])'
}

create() {
  local pub="${1:-}"
  [ -n "$pub" ] && [ -f "$pub" ] || { echo "give the path of your PUBLIC key file, e.g. ~/.ssh/id_ed25519_personal.pub"; exit 2; }
  case "$pub" in *.pub) ;; *) echo "that is not a .pub file; send only the public key"; exit 2;; esac
  [ -f "$STATE" ] && { echo "a pod was already created by this script ($(cat $STATE)). Run status, or terminate it first."; exit 1; }
  local pubtxt; pubtxt=$(tr -d '\n' < "$pub")
  price || exit 1
  printf 'Create ONE %s pod with an %s GB disk and start billing? [y/N] ' "$GPU" "$DISK_GB"
  read -r ans; [ "$ans" = y ] || { echo "cancelled, nothing was created"; exit 0; }
  local q out
  q="mutation { podFindAndDeployOnDemand(input: { cloudType: ALL, gpuCount: 1, volumeInGb: 0, containerDiskInGb: $DISK_GB, minVcpuCount: 4, minMemoryInGb: 32, gpuTypeId: \"$GPU\", name: \"wardeniq-bench\", imageName: \"$IMAGE\", dockerArgs: \"\", ports: \"22/tcp\", env: [{ key: \"SSH_PUBLIC_KEY\", value: \"$pubtxt\" }] }) { id costPerHr machineId } }"
  out=$(gql "$q")
  printf '%s' "$out" | pyj '
import json, sys
d = json.load(sys.stdin)
if "data" not in d and not d.get("errors"): print("RunPod did not accept the request (wrong key, or the key lacks permission):", str(d)[:200]); sys.exit(2)
if d.get("errors"): print("RunPod refused:", d["errors"][0].get("message")); sys.exit(1)
p = d["data"]["podFindAndDeployOnDemand"]
open(".pod-id", "w").write(p["id"])
print("created pod", p["id"], "at $%s per hour. Billing has started." % p["costPerHr"])' || exit 1
  echo "next: bash scripts/runpod/pod.sh status"
}

status() {
  [ -f "$STATE" ] || { echo "no pod created by this script"; exit 1; }
  local id; id=$(cat "$STATE")
  for i in $(seq 1 60); do
    gql "query { pod(input: {podId: \"$id\"}) { id desiredStatus costPerHr runtime { uptimeInSeconds ports { ip isIpPublic privatePort publicPort type } } } }" | pyj '
import json, sys
d = json.load(sys.stdin)
if "data" not in d and not d.get("errors"): print("RunPod did not accept the request (wrong key, or the key lacks permission):", str(d)[:200]); sys.exit(2)
if d.get("errors"): print("ERR", d["errors"][0].get("message")); sys.exit(2)
p = d["data"]["pod"]
if not p: print("GONE"); sys.exit(3)
r = p.get("runtime")
if r:
    for x in r.get("ports") or []:
        if x["privatePort"] == 22 and x["isIpPublic"]:
            print("READY host=%s port=%s cost_per_hr=%s uptime_s=%s" % (x["ip"], x["publicPort"], p["costPerHr"], r["uptimeInSeconds"])); sys.exit(0)
print("WAIT", p["desiredStatus"]); sys.exit(1)'
    rc=$?
    [ $rc -eq 0 ] && exit 0
    [ $rc -ge 2 ] && exit 1
    sleep 10
  done
  echo "not ready after 10 minutes; check the pod in the console"; exit 1
}

terminate() {
  [ -f "$STATE" ] || { echo "no pod created by this script"; exit 1; }
  local id; id=$(cat "$STATE")
  printf 'Terminate pod %s (billing stops, its disk is deleted)? [y/N] ' "$id"
  read -r ans; [ "$ans" = y ] || { echo "cancelled"; exit 0; }
  gql "mutation { podTerminate(input: {podId: \"$id\"}) }" | pyj '
import json, sys
d = json.load(sys.stdin)
if "data" not in d and not d.get("errors"): print("RunPod did not accept the request (wrong key, or the key lacks permission):", str(d)[:200]); sys.exit(2)
print("RunPod refused:", d["errors"][0].get("message")) if d.get("errors") else print("terminated")' && rm -f "$STATE"
}

case "${1:-}" in
  price) price;;
  create) shift; create "$@";;
  status) status;;
  terminate) terminate;;
  *) sed -n 2,16p "$0"; exit 2;;
esac
