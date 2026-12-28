
import threading
import time
from contextlib import contextmanager

from core.config import HEARTBEAT_MAX_SILENCE_SECONDS
from core.logging_setup import get_logger
from core.state import store

# Comfortably under BOTH watchdogs above (120s frontend, 600s backend default)
# so neither ever mistakes a live worker for a dead one.
HEARTBEAT_SECONDS = 45

log = get_logger("heartbeat")


@contextmanager
def heartbeat(jid, message=None, interval=HEARTBEAT_SECONDS, max_silence=HEARTBEAT_MAX_SILENCE_SECONDS):
    """Re-touch `updated_at` on job `jid` every `interval` seconds while the
    wrapped block makes forward progress, up to `max_silence` seconds without
    progress. Stops as soon as the block exits, the job reaches a final status,
    or `max_silence` elapses with no progress (`update_job_progress`,
    `merge_job_result`, an explicit `update_job`, or a changing dynamic
    `message()` caption), allowing `sweep_stale_jobs()` to reap hung workers.

    `message` controls the stage caption written on each tick:
      * None (default) — reuse whatever stage is already on the job, so the
        caption stays exactly what the worker itself last set; only the
        timestamp refreshes.
      * a string — a fixed caption for the whole block.
      * a zero-arg callable — re-invoked on every tick, for a caption that
        changes mid-block (e.g. "embedding {repo} — {path}").
    """
    stop = threading.Event()
    started_at = time.time()

    def _call_message():
        if not callable(message):
            return None
        try:
            return message()
        except Exception:  # noqa: BLE001
            return None

    last_dynamic = _call_message() if callable(message) else None
    last_dynamic_progress_at = None

    def _caption(current_stage, msg_val=None):
        if callable(message):
            return msg_val or current_stage or "working…"
        return message or current_stage or "working…"

    def _last_progress_ts(j):
        timestamps = []
        if isinstance(j.get("progress_at"), (int, float)):
            timestamps.append(float(j["progress_at"]))
        logs = j.get("logs")
        if isinstance(logs, list) and logs:
            last_entry = logs[-1]
            if isinstance(last_entry, dict) and isinstance(last_entry.get("at"), (int, float)):
                timestamps.append(float(last_entry["at"]))
        if isinstance(last_dynamic_progress_at, (int, float)):
            timestamps.append(float(last_dynamic_progress_at))
        if timestamps:
            return max(timestamps)
        if isinstance(j.get("created_at"), (int, float)):
            return float(j["created_at"])
        return started_at

    def _loop():
        nonlocal last_dynamic, last_dynamic_progress_at
        while not stop.wait(interval):
            try:
                j = store.get_job(jid)
                if not j or j.get("status") != "running":
                    return   # job already finished/failed elsewhere — stop quietly
                msg_val = _call_message()
                msg_advanced = callable(message) and bool(msg_val) and msg_val != last_dynamic
                caption = _caption(j.get("stage"), msg_val)
                if msg_advanced:
                    last_dynamic = msg_val
                    last_dynamic_progress_at = time.time()
                    store.update_job(jid, stage=caption)
                    continue
                if max_silence is not None and max_silence > 0:
                    idle_s = time.time() - _last_progress_ts(j)
                    if idle_s >= max_silence:
                        log.warning(
                            "job=%s heartbeat halted after %.1fs without progress (limit=%ss, stage=%r)",
                            jid, idle_s, max_silence, j.get("stage"),
                        )
                        return
                beat = getattr(store, "beat_job_heartbeat", None)
                if callable(beat):
                    beat(jid, stage=caption)
                else:
                    store.update_job(jid, stage=caption)
            except Exception:  # noqa: BLE001
                pass   # never let heartbeat bookkeeping crash the actual worker

    thread = threading.Thread(target=_loop, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=1)
