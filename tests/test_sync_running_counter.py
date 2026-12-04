"""SYNC["running"] is a counter of active syncs (issue #177 follow-up).

The Sync button and repo-connect paths call sync_repo() directly in a
thread, outside the poller loop, so the flag must be set there too — and a
counter keeps overlapping syncs from clearing each other's state. A plain
boolean set/unset inside sync_repo would let the first sync to finish clear
the flag while the second is still ingesting, and the dashboard note would
vanish mid-sync.

Reproduced with fakes (no MongoDB, no GitHub): a stubbed GitHub client and
an ingest stub that observes SYNC["running"] while the sync runs.
"""
import threading

import pytest

import background.poller as poller


class _FakeRepos:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query=None):
        return [dict(d) for d in self.docs
                if all(d.get(k) == v for k, v in (query or {}).items())]


class _FakeStore:
    def __init__(self, repo):
        self.repos = _FakeRepos([repo])
        self.synced = {}

    def set_repo_synced(self, rid, newest):
        self.synced[rid] = newest


class _FakeGitHub:
    def __init__(self, pulls=None, error=None):
        self.pulls = pulls or []
        self.error = error

    def list_pulls(self, owner, name, state="all", per_page=30, page=1):
        if self.error is not None:
            raise self.error
        # sync_repo paginates (#178): one page of pulls, then an empty page
        # so the loop stops (len(batch) < per_page).
        return list(self.pulls) if page == 1 else []


def _repo():
    return {"_id": "r1", "project_id": "p1", "full_name": "org/a",
            "owner": "org", "name": "a", "last_synced": 0}


@pytest.fixture
def _wired(monkeypatch):
    """Point sync_repo at fakes; return (fake_store, seen_counts)."""
    seen = []
    store = _FakeStore(_repo())
    monkeypatch.setattr(poller, "store", store)
    monkeypatch.setattr(poller, "_oid", lambda rid: rid)
    monkeypatch.setattr(poller, "project_github_token", lambda pid: "tok")
    monkeypatch.setattr(poller, "SYNC",
                        {"running": 0, "last": None, "ingested": 0,
                         "mapped": 0, "errors": []})
    # record_sync_error writes to core.state's own SYNC, not the patched
    # dict above -- point it at the fake so error assertions can read it.
    monkeypatch.setattr(poller, "record_sync_error",
                        lambda msg: poller.SYNC["errors"].append(msg))

    def _ingest(repo, pr):
        seen.append(poller.SYNC["running"])
        # sync_repo treats a None return as a swallowed ingest failure
        # (#211), so a successful ingest must return a pr id.
        return "pr-1"

    monkeypatch.setattr(poller, "ingest_pr_tracked", _ingest)
    return store, seen


def _github(monkeypatch, pulls=None, error=None):
    client = _FakeGitHub(pulls, error)
    monkeypatch.setattr(poller.github, "GitHub",
                        lambda token, api: client)
    return client


class TestSyncRepoRunningCounter:
    def test_running_is_one_while_ingesting(self, monkeypatch, _wired):
        store, seen = _wired
        _github(monkeypatch, pulls=[{"number": 1,
                                     "updated_at": "2026-11-01T00:00:00Z"}])
        poller.sync_repo("r1")
        assert seen == [1]
        assert poller.SYNC["running"] == 0
        assert store.synced == {"r1": 1793491200.0}

    def test_running_returns_to_zero_when_listing_fails(
            self, monkeypatch, _wired):
        _github(monkeypatch, error=RuntimeError("boom"))
        poller.sync_repo("r1")
        assert poller.SYNC["running"] == 0
        assert poller.SYNC["errors"] == ["org/a list: boom"]

    def test_overlapping_syncs_do_not_clear_each_other(
            self, monkeypatch, _wired):
        store, seen = _wired
        entered = threading.Barrier(3)  # both workers + this thread
        release = threading.Event()
        max_seen = []

        def _blocking_ingest(repo, pr):
            max_seen.append(poller.SYNC["running"])
            entered.wait(timeout=10)
            release.wait(timeout=10)
            return "pr-1"

        monkeypatch.setattr(poller, "ingest_pr_tracked", _blocking_ingest)
        _github(monkeypatch, pulls=[{"number": 1,
                                     "updated_at": "2026-11-01T00:00:00Z"}])

        first = threading.Thread(target=poller.sync_repo, args=("r1",))
        second = threading.Thread(target=poller.sync_repo, args=("r1",))
        first.start()
        second.start()
        entered.wait(timeout=10)
        # Both syncs are inside ingest at once: the counter must be 2, and
        # the first one finishing must leave it at 1, not 0.
        assert poller.SYNC["running"] == 2
        assert max(max_seen) == 2
        release.set()
        first.join(timeout=10)
        second.join(timeout=10)
        assert poller.SYNC["running"] == 0

    def test_sync_repo_increments_under_lock(self, monkeypatch, _wired):
        # The counter update is atomic across threads (#177 follow-up): hold
        # SYNC_LOCK in this thread and a sync_repo() in another thread must
        # block on the increment until the lock is released, instead of
        # racing += 1 / -= 1 and losing an update.
        store, seen = _wired
        _github(monkeypatch, pulls=[{"number": 1,
                                     "updated_at": "2026-11-01T00:00:00Z"}])
        assert hasattr(poller.SYNC_LOCK, "acquire") \
            and hasattr(poller.SYNC_LOCK, "release")
        poller.SYNC_LOCK.acquire()
        done = threading.Event()
        try:
            worker = threading.Thread(
                target=lambda: (poller.sync_repo("r1"), done.set()))
            worker.start()
            assert not done.wait(timeout=2), \
                "sync_repo finished while SYNC_LOCK was held"
        finally:
            poller.SYNC_LOCK.release()
        assert done.wait(timeout=5)
        assert seen == [1]
        assert poller.SYNC["running"] == 0

    def test_dashboard_route_reports_counter(self, monkeypatch):
        import api.routes.system as system

        payload = {"counts": {"pull_requests": 5}, "projects": []}
        monkeypatch.setattr(system, "_current_user", lambda req: {"id": "u1"})
        monkeypatch.setattr(system, "_allowed_project_ids", lambda user: None)

        class _FakeDashboardStore:
            def dashboard(self, project_ids=None):
                return dict(payload)

        monkeypatch.setattr(system, "store", _FakeDashboardStore())
        monkeypatch.setattr(system, "SYNC",
                            {"running": 2, "last": None, "ingested": 7,
                             "mapped": 5, "errors": []})
        out = system.dashboard(request=None)
        assert out["sync"] == {"running": 2, "ingested": 7}
