"""A running job's token usage is saved as it goes, not only when the job ends."""

import time

import usage
import workers.registry as reg


def test_usage_is_saved_while_the_job_runs(monkeypatch):
    saved = []

    class S:
        def get_settings(self):
            return {}

        def set_job_usage(self, jid, u):
            saved.append((jid, u["total_tokens"]))

    monkeypatch.setattr(reg, "store", S())
    rec = usage.start()
    try:
        with reg._live_usage("j1", rec, interval=0.05):
            usage.record("claude-opus-5-5", 1000, 100)
            time.sleep(0.2)
            usage.record("claude-opus-5-5", 1000, 100)
            time.sleep(0.2)
    finally:
        usage.stop()
    assert saved, "nothing was saved while the job ran"
    assert saved[0] == ("j1", 1100)
    assert saved[-1] == ("j1", 2200)


def test_snapshot_is_a_copy():
    rec = {"m": {"calls": 1, "prompt_tokens": 5, "completion_tokens": 0, "kind": "llm"}}
    snap = usage.snapshot(rec)
    rec["m"]["calls"] = 9
    assert snap["m"]["calls"] == 1
    assert usage.snapshot(None) == {}


def test_nothing_is_saved_for_a_job_that_spent_nothing(monkeypatch):
    calls = []

    class S:
        def get_settings(self):
            return {}

        def set_job_usage(self, jid, u):
            calls.append(jid)

    monkeypatch.setattr(reg, "store", S())
    with reg._live_usage("j2", {}, interval=0.02):
        time.sleep(0.1)
    assert calls == []
