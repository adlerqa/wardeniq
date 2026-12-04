#!/usr/bin/env bash
# Run ON THE MAC. Forwards local port 21434 to the pod's Ollama over SSH, so nothing is
# exposed to the internet. 21434 keeps it apart from the Mac's own Ollama on 11434.
# Usage: bash tunnel.sh POD_HOST POD_SSH_PORT [path/to/private_key]
set -eu
HOST="${1:?pod host or ip}"; PORT="${2:?pod ssh port}"; KEY="${3:-$HOME/.ssh/id_ed25519}"
exec ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -i "$KEY" -p "$PORT" -L 127.0.0.1:21434:127.0.0.1:11434 "root@$HOST"
