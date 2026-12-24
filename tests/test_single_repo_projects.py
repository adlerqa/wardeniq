"""Projects with one repository and/or no separate test repository.

repo_type is app OR test, so a repo holding both the code and its tests could only get
one half of the product: as "app" it was never scanned for tests, as "test" it lost
webhooks and code analysis. `contains_tests` on an app repo closes that gap; the "mono"
kind labels a repo that is neither backend nor frontend.
"""
import io
import tarfile

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

import auth
import automation
import main
from api.routes import code_coverage, repos_prs
from core.deps import _has_scannable_tests, _is_app_repo
from store import Store
from workers import repo_scan_worker

client = TestClient(main.app)
PID = "6a7edbddc0ffee1234567890"


class FakeCollection:
    def __init__(self, docs=None):
        self.docs = docs or []

    def _matches(self, doc, query):
        for k, v in (query or {}).items():
            if k == "$or":
                if not any(self._matches(doc, b) for b in v):
                    return False
            elif isinstance(v, dict) and "$in" in v:
                if doc.get(k) not in v["$in"]:
                    return False
            elif isinstance(v, dict) and "$exists" in v:
                if (k in doc) != v["$exists"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True

    def find(self, query=None, *a):
        class Cursor(list):
            def sort(self, *a, **k):
                return self
        return Cursor(dict(d) for d in self.docs if self._matches(d, query))

    def find_one(self, query=None, *a):
        return next(iter(self.find(query)), None)

    def count_documents(self, query=None):
        return len(self.find(query))

    def insert_one(self, doc):
        doc = {**doc, "_id": ObjectId()}
        self.docs.append(doc)
        return type("R", (), {"inserted_id": doc["_id"]})

    def update_one(self, query, update):
        for d in self.docs:
            if self._matches(d, query):
                d.update(update.get("$set", {}))
                for k in update.get("$unset", {}):
                    d.pop(k, None)
                return

    def delete_one(self, query):
        self.delete_many(query)

    def delete_many(self, query):
        self.docs = [d for d in self.docs if not self._matches(d, query)]


@pytest.fixture
def store():
    s = Store.__new__(Store)
    s.repos, s.prs = FakeCollection(), FakeCollection()
    s.db = {"test_repo_cases": FakeCollection()}
    return s


def _names(repos):
    return [r["name"] for r in repos]


# ---------------------------------------------------------------------- store
def test_app_repo_with_tests_is_listed_as_both_app_and_test(store):
    store.add_repo("p", "o", "mono", "u", "mono", contains_tests=True)
    store.add_repo("p", "o", "api", "u", "BE")
    store.add_repo("p", "o", "e2e", "u", "test", repo_type="test")
    assert _names(store.repos_for_project("p", repo_type="app")) == ["mono", "api"]
    assert _names(store.repos_for_project("p", repo_type="test")) == ["mono", "e2e"]


def test_reconnecting_without_the_flag_keeps_the_setting(store):
    rid = store.add_repo("p", "o", "mono", "u", "mono", contains_tests=True)
    assert store.add_repo("p", "o", "mono", "u", "mono") == rid
    assert store.get_repo(rid)["contains_tests"] is True


def test_turning_the_flag_off_drops_only_that_repos_scanned_tests(store):
    rid = store.add_repo("p", "o", "mono", "u", "mono", contains_tests=True)
    cases = store.db["test_repo_cases"]
    cases.docs = [{"repo_id": rid}, {"repo_id": "other"}]
    store.set_repo_contains_tests(rid, False)
    assert store.repos_for_project("p", repo_type="test") == []
    assert cases.docs == [{"repo_id": "other"}]


@pytest.mark.parametrize("first,change,kept", [
    ({"contains_tests": True}, lambda s, rid: s.delete_repo(rid), False),
    ({"repo_type": "test"}, lambda s, rid: s.delete_repo(rid), False),
    ({"contains_tests": True},
     lambda s, rid: s.add_repo("p", "o", "r", "u", "BE", contains_tests=False), False),
    ({"repo_type": "test"}, lambda s, rid: s.add_repo("p", "o", "r", "u", "BE"), False),
    ({"contains_tests": True}, lambda s, rid: s.add_repo("p", "o", "r", "u", "BE"), True),
    ({"repo_type": "test"},
     lambda s, rid: s.add_repo("p", "o", "r", "u", "test", repo_type="test"), True),
])
def test_scanned_tests_last_only_while_the_repo_is_a_test_source(store, first, change, kept):
    rid = store.add_repo("p", "o", "r", "u", "BE", **first)
    store.db["test_repo_cases"].docs = [{"repo_id": rid}, {"repo_id": "other"}]
    store.set_repo_scan_status(rid, "done", scan_cases_count=1, last_scan_at=1.0)
    change(store, rid)
    left = [d["repo_id"] for d in store.db["test_repo_cases"].docs]
    assert left == ([rid, "other"] if kept else ["other"])
    for repo in store.repos.docs:   # none left after a delete
        assert ("scan_status" in repo, "scan_cases_count" in repo, "last_scan_at" in repo) \
            == (kept, kept, kept)


@pytest.mark.parametrize("repo,is_app,scannable", [
    ({"repo_type": "app"}, True, False),
    ({"repo_type": "app", "contains_tests": True}, True, True),
    ({"repo_type": "test"}, False, True),
    ({}, False, False),
    (None, False, False),
    ({"contains_tests": True}, True, True),      # legacy repo with no repo_type
])
def test_repo_roles(repo, is_app, scannable):
    assert _is_app_repo(repo) is is_app
    assert _has_scannable_tests(repo) is scannable


# ------------------------------------------------------------------------ API
@pytest.fixture
def api(monkeypatch):
    state = {"role": "admin", "repo": {"id": "r1", "project_id": PID, "repo_type": "app",
                                       "full_name": "o/mono"},
             "added": [], "flag": [], "kind": [], "jobs": []}
    monkeypatch.setattr(main.store, "get_user", lambda uid: {
        "id": "u1", "email": "u1@example.com", "role": state["role"], "active": True,
        "session_version": 0, "all_projects": True})
    monkeypatch.setattr(main.store, "add_audit", lambda *a, **k: True)
    monkeypatch.setattr(main.store, "get_repo", lambda rid: state["repo"])
    monkeypatch.setattr(main.store, "add_repo",
                        lambda *a, **k: state["added"].append((a, k)) or "r1")
    monkeypatch.setattr(main.store, "set_repo_contains_tests",
                        lambda rid, on: state["flag"].append((rid, on)))
    monkeypatch.setattr(main.store, "set_repo_kind",
                        lambda rid, kind: state["kind"].append((rid, kind)))
    monkeypatch.setattr(repos_prs, "project_github_token", lambda pid: "ghp_FAKE")

    class GH:
        def __init__(self, *a): pass
        def get_repo(self, *a): return {}
        def list_webhooks(self, *a): return []
        def register_pr_webhook(self, *a): return {"id": 7}

    class NoThread:
        def __init__(self, *a, **k): pass
        def start(self): pass

    monkeypatch.setattr(repos_prs.github, "GitHub", GH)
    monkeypatch.setattr(repos_prs.threading, "Thread", NoThread)
    monkeypatch.setattr(repos_prs.crypto, "encrypt", lambda s: "enc")
    monkeypatch.setattr(code_coverage, "launch_job",
                        lambda *a, **k: state["jobs"].append(a) or "j1")
    return state


def _post(path, body=None):
    return client.post(path, json=body,
                       cookies={auth.SESSION_COOKIE: auth.sign_session("u1", 0)})


def test_connecting_a_mono_repo_keeps_the_webhook_and_stores_the_flag(api):
    r = _post(f"/api/projects/{PID}/repos",
              {"repo_full_name": "o/mono", "kind": "monorepo", "contains_tests": True})
    assert r.status_code == 200 and r.json()["webhook_configured"] is True
    args, kwargs = api["added"][0]
    assert args[4] == "mono"
    assert kwargs["repo_type"] == "app" and kwargs["contains_tests"] is True


def test_flag_is_left_unspecified_when_the_client_omits_it(api):
    _post(f"/api/projects/{PID}/repos", {"repo_full_name": "o/api"})
    assert api["added"][0][1]["contains_tests"] is None


def test_toggle_on_an_app_repo(api):
    r = _post("/api/repos/r1/contains-tests", {"contains_tests": True})
    assert r.status_code == 200 and api["flag"] == [("r1", True)]


@pytest.mark.parametrize("repo,status", [
    ({"repo_type": "test"}, 400),
    ({"repo_type": "app", "scan_status": "running"}, 409),
])
def test_toggle_refusals(api, repo, status):
    api["repo"] = {"id": "r1", "project_id": PID, **repo}
    assert _post("/api/repos/r1/contains-tests", {"contains_tests": False}).status_code == status
    assert api["flag"] == []


def test_toggle_is_admin_only(api):
    api["role"] = "editor"
    assert _post("/api/repos/r1/contains-tests", {"contains_tests": True}).status_code == 403


@pytest.mark.parametrize("sent,stored", [
    ("FE", "FE"), ("infra", "infra"), ("monorepo", "mono"), ("nonsense", None)])
def test_change_kind_of_a_connected_repo(api, sent, stored):
    r = _post("/api/repos/r1/kind", {"kind": sent})
    assert r.status_code == (200 if stored else 400)
    assert api["kind"] == ([("r1", stored)] if stored else [])


def test_change_kind_is_admin_only(api):
    api["role"] = "editor"
    assert _post("/api/repos/r1/kind", {"kind": "FE"}).status_code == 403


def test_rescan_accepts_an_app_repo_only_when_it_contains_tests(api):
    path = f"/api/projects/{PID}/repos/r1/rescan"
    assert _post(path).status_code == 400
    api["repo"]["contains_tests"] = True
    assert _post(path).status_code == 200
    assert api["jobs"][0][0] == "test_repo_scan"


# ----------------------------------------------------------------------- scan
@pytest.mark.parametrize("path,dedicated,mixed", [
    ("src/features/login/LoginForm.tsx", True, False),
    ("docs/features/login.md", True, False),
    ("features/login.feature", True, True),
    ("src/features/login/LoginForm.test.tsx", True, True),
    ("src/features/login/__tests__/form.ts", True, True),
    ("tests/test_login.py", True, True),
    ("src/app.py", False, False),
])
def test_ambiguous_folders_are_not_tests_next_to_app_code(path, dedicated, mixed):
    assert automation.is_test_path(path) is dedicated
    assert automation.is_test_path(path, mixed_repo=True) is mixed


def _tarball(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(f"o-r-sha/{name}")
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text.encode()))
    return buf.getvalue()


@pytest.mark.parametrize("repo,titles", [
    ({"repo_type": "app", "contains_tests": True}, ["user can log in"]),
    ({"repo_type": "test"}, ["Login feature overview", "user can log in"]),
    ({"repo_type": "app"}, None),
])
def test_scan_worker(monkeypatch, repo, titles):
    repo = {"id": "r1", "project_id": "p", "owner": "o", "name": "r", "full_name": "o/r", **repo}
    saved, jobs = [], []

    class FakeStore:
        def __getattr__(self, name):
            return lambda *a, **k: None
        def get_repo(self, rid): return repo
        def list_features(self, **k): return []
        def list_test_repo_cases(self, **k): return []
        def replace_test_repo_cases(self, pid, rid, cases): saved.append(cases)
        def update_job(self, jid, **k): jobs.append(k)

    class GH:
        def __init__(self, *a): pass
        def list_commits(self, *a, **k): return []
        def get_archive(self, *a):
            return _tarball({"docs/features/login.md": "# Login feature overview\n",
                             "tests/login.spec.ts": 'test("user can log in", () => {})'})

    monkeypatch.setattr(repo_scan_worker, "store", FakeStore())
    monkeypatch.setattr(repo_scan_worker, "project_github_token", lambda pid: "t")
    monkeypatch.setattr(repo_scan_worker, "current_llm", lambda: None)
    monkeypatch.setattr(repo_scan_worker.github, "GitHub", GH)
    repo_scan_worker._test_repo_scan_worker("j", {"repo_id": "r1"})
    if titles is None:
        assert saved == [] and jobs[0]["status"] == "failed"
    else:
        assert [c["title"] for c in saved[0]] == titles and jobs == []
