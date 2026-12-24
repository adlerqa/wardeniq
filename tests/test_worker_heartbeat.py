"""Regression tests for progress-bounded worker heartbeats (#140).

Verifies that `workers.heartbeat.heartbeat` keeps active workers alive across
long intervals when forward progress continues (via `update_job_progress`,
`merge_job_result`, explicit `update_job`, or changing callable `message()`
captions), while halting heartbeats after `max_silence` without progress so
`sweep_stale_jobs()` can fail hung/deadlocked workers and unblock migrations.
"""

import os
import subprocess
import sys
import threading
import time

import mongomock
import pytest
from store import Store
from workers import heartbeat as hb_mod
from workers import registry


def _make_job_store():
    s = Store.__new__(Store)
    s.db = mongomock.MongoClient().db
    return s


def test_deadlocked_worker_stops_heartbeating_and_is_reaped(monkeypatch):
    s = _make_job_store()
    monkeypatch.setattr(hb_mod, "store", s)
    jid = s.create_job("generate", {"project_id": "p1"}, project_id="p1")

    initial = s.get_job(jid)
    assert initial is not None
    # Simulate a job whose last real progress occurred slightly in the past so the
    # silence window expires quickly after a couple of keep-alive ticks.
    stale_progress = time.time() - 0.10
    s.db["jobs"].update_one(
        {"_id": s.db["jobs"].find_one()["_id"]},
        {"$set": {"progress_at": stale_progress}},
    )

    seen_updates = []
    orig_beat = s.beat_job_heartbeat

    def _spy_beat(job_id, stage=None):
        seen_updates.append(time.time())
        orig_beat(job_id, stage=stage)

    monkeypatch.setattr(s, "beat_job_heartbeat", _spy_beat)

    release = threading.Event()
    entered = threading.Event()

    def _blocked_worker():
        with hb_mod.heartbeat(jid, interval=0.02, max_silence=0.16):
            entered.set()
            release.wait(2.0)

    t = threading.Thread(target=_blocked_worker, daemon=True)
    t.start()
    try:
        assert entered.wait(1.0)
        # Wait past max_silence so heartbeat stops beating cleanly while blocked.
        time.sleep(0.22)
        beats_before_freeze = len(seen_updates)
        assert beats_before_freeze >= 1

        frozen_job = s.get_job(jid)
        assert frozen_job is not None
        frozen_updated_at = frozen_job["updated_at"]

        # Confirm heartbeat has stopped touching updated_at even though worker is still blocked.
        time.sleep(0.10)
        assert len(seen_updates) == beats_before_freeze
        assert s.get_job(jid)["updated_at"] == frozen_updated_at

        # Backdate updated_at past TTL and confirm stale-job sweeper fails the wedged job.
        s.db["jobs"].update_one(
            {"_id": s.db["jobs"].find_one()["_id"]},
            {"$set": {"updated_at": time.time() - 10.0}},
        )
        swept = s.sweep_stale_jobs(ttl_seconds=1.0)
        assert swept == 1

        failed = s.get_job(jid)
        assert failed is not None
        assert failed["status"] == "failed"
        assert "Worker heartbeat lost" in (failed.get("error") or "")
    finally:
        release.set()
        t.join(timeout=1.0)


def test_active_worker_progress_keeps_heartbeat_alive_past_max_silence(monkeypatch):
    s = _make_job_store()
    monkeypatch.setattr(hb_mod, "store", s)
    jid = s.create_job("generate", {"project_id": "p1"}, project_id="p1")

    beat_count = 0
    orig_beat = s.beat_job_heartbeat

    def _spy_beat(job_id, stage=None):
        nonlocal beat_count
        beat_count += 1
        orig_beat(job_id, stage=stage)

    monkeypatch.setattr(s, "beat_job_heartbeat", _spy_beat)

    with hb_mod.heartbeat(jid, interval=0.02, max_silence=0.10):
        for step in range(4):
            time.sleep(0.05)
            s.update_job_progress(jid, f"step {step}", progress=step * 25)
        # Running total exceeds max_silence (0.20s > 0.10s), yet sweeping does not kill it.
        assert s.sweep_stale_jobs(ttl_seconds=0.08) == 0

    job = s.get_job(jid)
    assert job is not None
    assert job["status"] == "running"
    assert beat_count >= 1


def test_dynamic_callable_caption_advances_progress_while_static_halts(monkeypatch):
    s = _make_job_store()
    monkeypatch.setattr(hb_mod, "store", s)
    jid = s.create_job("code_index", {}, project_id="p1")

    caption = ["starting"]
    with hb_mod.heartbeat(jid, message=lambda: caption[0], interval=0.02, max_silence=0.10):
        time.sleep(0.04)
        caption[0] = "embedding chunk 1"
        time.sleep(0.04)
        caption[0] = "embedding chunk 2"
        time.sleep(0.04)
        assert s.get_job(jid)["stage"] == "embedding chunk 2"
        # Now freeze caption past max_silence to simulate wedged indexer.
        time.sleep(0.16)
        frozen_at = s.get_job(jid)["updated_at"]
        time.sleep(0.06)
        assert s.get_job(jid)["updated_at"] == frozen_at


def test_hung_launch_job_no_longer_blocks_migration_after_reap(monkeypatch):
    s = _make_job_store()
    monkeypatch.setattr(hb_mod, "store", s)
    monkeypatch.setattr(registry, "store", s)
    monkeypatch.setattr(
        registry,
        "heartbeat",
        lambda job_id, *a, **k: hb_mod.heartbeat(job_id, interval=0.02, max_silence=0.10),
    )

    release = threading.Event()
    monkeypatch.setitem(registry.JOB_WORKERS, "generate", lambda _jid, _p: release.wait(2.0))

    try:
        jid = registry.launch_job("generate", {})
        assert s.has_running_job() is not None
        # Let silence budget elapse so heartbeat halts, then backdate updated_at past TTL.
        time.sleep(0.16)
        s.db["jobs"].update_one(
            {"_id": s.db["jobs"].find_one()["_id"]},
            {"$set": {"updated_at": time.time() - 5.0}},
        )
        assert s.sweep_stale_jobs(ttl_seconds=1.0) == 1
        assert s.get_job(jid)["status"] == "failed"
        assert s.has_running_job() is None
    finally:
        release.set()


@pytest.mark.parametrize(
    "llm_timeout,explicit_silence,expected",
    [
        ("", "", "1800"),
        ("600", "", "1800"),
        ("3600", "", "3600"),
        ("3600.2", "", "3601"),
        ("3600", "900", "900"),
        ("3600", "0", "0"),
    ],
)
def test_heartbeat_max_silence_respects_llm_timeout_and_override(
    llm_timeout, explicit_silence, expected
):
    app_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../app"))
    env = {
        **os.environ,
        "LLM_TIMEOUT_SECONDS": llm_timeout,
        "HEARTBEAT_MAX_SILENCE_SECONDS": explicit_silence,
    }
    out = subprocess.run(
        [sys.executable, "-c", "from core.config import HEARTBEAT_MAX_SILENCE_SECONDS; print(HEARTBEAT_MAX_SILENCE_SECONDS)"],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == expected
