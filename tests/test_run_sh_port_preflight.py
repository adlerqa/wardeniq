"""Port pre-flight + container-state checks in run.sh (issue #190).

Same harness as tests/test_run_sh_db_selection.py: the REAL run.sh runs
end-to-end in an isolated temp directory with fake `docker`/`curl` first on
PATH, so no real container or network is ever touched. Port occupancy is
real, not faked: tests bind an actual listening socket on 127.0.0.1, but on
a FREE EPHEMERAL port passed via WARDENIQ_APP_PORT / WARDENIQ_OLLAMA_PORT --
never the real 8001/11434 -- so the suite does not depend on those ports
being free on the machine running it (review on #213).

The fake `docker` models the two listings run.sh consults: the global
`docker ps [-a]` (used by warden_publishes_port) and the project-scoped
`docker compose ps -a --orphans=false` (used by the dead/failing-container
checks). Note what the fake does NOT model: real `docker compose ps -a`
lists orphan containers by default -- no compose file here sets `name:`,
so every set in this directory is the same Compose project and a stale
container from another set (e.g. warden-mongod-percona left over after
switching back from the Percona set) shows up in this set's listing. The
scoping in FAKE_COMPOSE_PS_A is therefore only faithful because run.sh
passes `--orphans=false` (Compose >= 2.24.0, #11220); the flag itself is
asserted by test_dead_container_check_passes_orphans_false, and the
pre-flag fallback by test_old_compose_without_orphans_flag_still_reports_dead.
"""
import contextlib
import os
import re
import shutil
import socket
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

FAKE_DOCKER = """#!/usr/bin/env bash
# Deterministic stand-in for `docker` -- never touches real containers.
if [ "$1" = "info" ]; then
  echo "${FAKE_KERNEL_VERSION:-6.1.0-generic}"
  exit 0
fi
if [ "$1" = "compose" ]; then
  # `ps --help` probe: run.sh checks whether this Compose supports
  # --orphans=false (v2.24.0+). FAKE_COMPOSE_NO_ORPHANS=1 simulates an
  # older Compose whose help lists no such flag.
  for arg in "$@"; do
    if [ "$arg" = "--help" ]; then
      echo "Usage: docker compose ps [OPTIONS] [SERVICE...]"
      if [ "$FAKE_COMPOSE_NO_ORPHANS" != "1" ]; then
        echo "      --orphans[=true]  Include orphaned services (not declared by project)"
      fi
      exit 0
    fi
  done
  # `ps`/`up` may sit behind -f flags (COMPOSE carries them when .env does
  # not pin COMPOSE_FILE), so scan all args, not just $2.
  for arg in "$@"; do
    if [ "$arg" = "ps" ]; then
      [ -n "$FAKE_COMPOSE_PS_ARGV_LOG" ] && printf '%s\n' "$*" >> "$FAKE_COMPOSE_PS_ARGV_LOG"
      echo "$FAKE_COMPOSE_PS_A"; exit 0
    fi
  done
  for arg in "$@"; do
    if [ "$arg" = "up" ]; then [ -n "$FAKE_UP_MARKER" ] && touch "$FAKE_UP_MARKER"; fi
  done
  [ "$FAKE_COMPOSE_FAIL" = "1" ] && exit 1
  exit 0
fi
if [ "$1" = "ps" ]; then
  if [ "$2" = "-a" ]; then echo "$FAKE_PS_A"; else echo "$FAKE_PS"; fi
  exit 0
fi
if [ "$1" = "logs" ]; then
  echo "$FAKE_LOGS"
  exit 0
fi
exit 0
"""

FAKE_CURL = """#!/usr/bin/env bash
echo '{"ready":true}'
exit 0
"""


@pytest.fixture()
def sandbox(tmp_path):
    """Temp dir with the REAL run.sh plus everything it touches, and fake
    docker/curl placed first on PATH."""
    shutil.copy(REPO_ROOT / "run.sh", tmp_path / "run.sh")
    os.chmod(tmp_path / "run.sh", 0o755)
    shutil.copy(REPO_ROOT / ".env.example", tmp_path / ".env.example")
    (tmp_path / "config").mkdir()
    (tmp_path / "collect-logs.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    os.chmod(tmp_path / "collect-logs.sh", 0o755)

    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    for name, content in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        p = bin_dir / name
        p.write_text(content)
        p.chmod(p.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return tmp_path, bin_dir


def _free_port():
    """A currently-free ephemeral port on 127.0.0.1."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _run(sandbox, env=None):
    tmp_path, bin_dir = sandbox
    full_env = {k: v for k, v in os.environ.items()
                if not k.startswith("WARDENIQ_") and not k.startswith("FAKE_")}
    full_env["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
    full_env["WARDENIQ_ASSUME_YES"] = "1"
    # Ephemeral ports by default: no test may depend on the real 8001/11434
    # being free. Tests that bind a listener pass their port explicitly.
    env = dict(env or {})
    env.setdefault("WARDENIQ_APP_PORT", str(_free_port()))
    env.setdefault("WARDENIQ_OLLAMA_PORT", str(_free_port()))
    full_env.update(env)
    return subprocess.run(
        ["./run.sh"], cwd=tmp_path, env=full_env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )


@contextlib.contextmanager
def _listener(port):
    """A real listening socket on 127.0.0.1:port -- a host process squatting
    it, as seen by run.sh's /dev/tcp probe."""
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(1)
    except OSError:
        pytest.skip(f"port {port} already occupied in this environment")
    try:
        yield
    finally:
        s.close()


# ------------------------------------------------------------ port pre-flight
def test_11434_occupied_by_host_process_fails_fast_before_up(sandbox):
    ollama_port = _free_port()
    marker = sandbox[0] / "up-called"
    with _listener(ollama_port):
        r = _run(sandbox, env={"FAKE_UP_MARKER": str(marker),
                               "WARDENIQ_OLLAMA_PORT": str(ollama_port)})
    assert r.returncode == 1, r.stderr
    assert f"port {ollama_port}" in r.stderr
    assert "host Ollama" in r.stderr
    assert not marker.exists()  # never reached `docker compose up`


def test_11434_occupied_but_by_our_own_container_proceeds(sandbox):
    ollama_port = _free_port()
    with _listener(ollama_port):
        r = _run(sandbox, env={
            "WARDENIQ_OLLAMA_PORT": str(ollama_port),
            "FAKE_PS": f"warden-ollama 0.0.0.0:{ollama_port}->{ollama_port}/tcp"})
    assert r.returncode == 0, r.stderr


def test_8001_occupied_fails_fast_before_up(sandbox):
    app_port = _free_port()
    marker = sandbox[0] / "up-called"
    with _listener(app_port):
        r = _run(sandbox, env={"FAKE_UP_MARKER": str(marker),
                               "WARDENIQ_APP_PORT": str(app_port)})
    assert r.returncode == 1, r.stderr
    assert f"port {app_port}" in r.stderr
    assert not marker.exists()


def test_app_only_mode_skips_the_11434_check(sandbox):
    # .env pins a compose set without the ollama file: a host Ollama on the
    # Ollama port is the expected configuration, not a collision.
    (sandbox[0] / ".env").write_text(
        "COMPOSE_FILE=docker-compose.app.yml:docker-compose.mongodb.yml\n")
    ollama_port = _free_port()
    with _listener(ollama_port):
        r = _run(sandbox, env={"WARDENIQ_OLLAMA_PORT": str(ollama_port)})
    assert r.returncode == 0, r.stderr


# ------------------------------------------------------- container-state gate
def test_dead_ollama_right_after_up_fails_fast_with_its_logs(sandbox):
    r = _run(sandbox, env={
        "FAKE_COMPOSE_PS_A": "warden-ollama Exited (1) 2 minutes ago",
        "FAKE_LOGS": "Error: listen tcp 0.0.0.0:11434: bind: address already in use"})
    assert r.returncode == 1, r.stderr
    assert "first failing container: warden-ollama" in r.stderr
    assert "bind: address already in use" in r.stderr


def test_one_shot_containers_exiting_zero_are_not_failures(sandbox):
    r = _run(sandbox, env={
        "FAKE_COMPOSE_PS_A": "warden-setup Exited (0) 3 minutes ago\n"
                             "warden-ollama-pull Exited (0) 2 minutes ago"})
    assert r.returncode == 0, r.stderr


def test_stale_container_from_another_compose_set_does_not_abort(sandbox):
    # Review repro for the scoping fix: a stale warden-mongod-percona left
    # over after switching back from the Percona set. The GLOBAL `docker
    # ps -a` listing still shows it, but the current (community) project's
    # `docker compose ps -a --orphans=false` listing does not -- and the
    # start must succeed. Fails on the pre-fix run.sh, which consulted the
    # global listing. (Real `ps -a` lists orphans by default, see the module
    # docstring: the empty FAKE_COMPOSE_PS_A here is what --orphans=false buys.)
    r = _run(sandbox, env={
        "FAKE_PS_A": "warden-mongod-percona Exited (0) 3 days ago",
        "FAKE_COMPOSE_PS_A": ""})
    assert r.returncode == 0, r.stderr


def test_stale_ollama_from_another_compose_set_does_not_abort_in_app_only_mode(sandbox):
    # Same scoping gap, app-only mode: a stale warden-ollama from an earlier
    # run with the ollama file in the set must not abort a start whose
    # current set excludes it.
    (sandbox[0] / ".env").write_text(
        "COMPOSE_FILE=docker-compose.app.yml:docker-compose.mongodb.yml\n")
    r = _run(sandbox, env={
        "FAKE_PS_A": "warden-ollama Exited (1) 3 days ago",
        "FAKE_COMPOSE_PS_A": ""})
    assert r.returncode == 0, r.stderr


def test_compose_up_failure_fails_fast_instead_of_waiting_5_minutes(sandbox):
    r = _run(sandbox, env={"FAKE_COMPOSE_FAIL": "1"})
    assert r.returncode == 1, r.stderr
    assert "docker compose up failed" in r.stderr


def test_dead_container_check_passes_orphans_false(sandbox):
    # Review on #213: real `docker compose ps -a` lists orphans by default
    # (no `name:` set, so all sets in this directory are one project) --
    # the scoping the fake models above only holds because run.sh passes
    # `--orphans=false`. Assert the flag reaches the compose ps invocation.
    # Fails on the pre-fix run.sh, which passes no such flag.
    argv_log = sandbox[0] / "compose-ps-argv.log"
    r = _run(sandbox, env={
        "FAKE_COMPOSE_PS_A": "warden-ollama Exited (1) 2 minutes ago",
        "FAKE_COMPOSE_PS_ARGV_LOG": str(argv_log)})
    assert r.returncode == 1, r.stderr
    assert "first failing container: warden-ollama" in r.stderr
    assert "--orphans=false" in argv_log.read_text()


def test_old_compose_without_orphans_flag_still_reports_dead(sandbox):
    # Same dead container, old Compose (help lists no --orphans flag):
    # run.sh must fall back to plain `ps -a` instead of failing on an
    # unknown flag, and still report the dead container.
    argv_log = sandbox[0] / "compose-ps-argv.log"
    r = _run(sandbox, env={
        "FAKE_COMPOSE_NO_ORPHANS": "1",
        "FAKE_COMPOSE_PS_A": "warden-ollama Exited (1) 2 minutes ago",
        "FAKE_COMPOSE_PS_ARGV_LOG": str(argv_log)})
    assert r.returncode == 1, r.stderr
    assert "first failing container: warden-ollama" in r.stderr
    assert "--orphans=false" not in argv_log.read_text()


def test_ps_orphans_expansion_is_portable_for_bash_32():
    # Review on #213: run.sh runs under `set -u`, and on the stock macOS
    # bash (3.2) expanding an empty array aborts with "unbound variable" --
    # so on an older Compose the PS_ORPHANS=() branch would crash instead
    # of falling back. The portable form is
    # ${PS_ORPHANS[@]+"${PS_ORPHANS[@]}"}. CI cannot see the crash (Linux
    # bash 5 accepts the bare form), so this pins the expansion textually
    # in both call sites, and checks the form's semantics directly: empty
    # expands to nothing, non-empty to the flag, both under `set -u`.
    run_sh = (REPO_ROOT / "run.sh").read_text()
    for fn in ("dead_containers", "failing_containers"):
        m = re.search(rf"{fn}\(\) \{{(.*?)\n\}}", run_sh, re.S)
        assert m is not None, fn
        body = m.group(1)
        assert '${PS_ORPHANS[@]+"${PS_ORPHANS[@]}"}' in body, fn
        # Bare "${PS_ORPHANS[@]}" must not appear outside the portable
        # form (the portable form itself contains it after `[@]+`).
        assert not re.search(r'(?<!\[@]\+)"\$\{PS_ORPHANS\[@\]\}"', body), fn
    snippet = (
        'set -u\n'
        'PS_ORPHANS=()\n'
        'out=$(printf "<%s>" ${PS_ORPHANS[@]+"${PS_ORPHANS[@]}"})\n'
        '[ "$out" = "<>" ] || exit 1\n'
        'PS_ORPHANS=(--orphans=false)\n'
        'out=$(printf "<%s>" ${PS_ORPHANS[@]+"${PS_ORPHANS[@]}"})\n'
        '[ "$out" = "<--orphans=false>" ] || exit 2\n'
    )
    r = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
