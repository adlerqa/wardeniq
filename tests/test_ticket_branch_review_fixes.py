"""Review findings 4-10 on #356: who may run a ticket branch check and how often, when a
stored result is judged again, head commits of long branches, GitLab commit details,
feature keys that aren't Jira keys, and how much of the code a Mind Map review read."""
import pytest
from fastapi.testclient import TestClient

import auth
import coverage as cov
import github
import gitlab
import main
from core.security import _min_role

client = TestClient(main.app)


# ---- 4: ticket branch checks cost money ---------------------------------------------------

def test_a_ticket_branch_check_is_admin_only():
    assert _min_role("POST", "/api/features/f1/ticket-branches") == "admin"


def _token(monkeypatch, scopes):
    doc = {"id": "t1", "name": "ci", "role": "editor", "all_projects": True, "project_ids": [],
           "scopes": scopes, "active": True, "created_at": 0, "created_by": None,
           "last_used_at": None, "expires_at": None, "revoked_at": None}
    h = auth.hash_token("wq_ci")
    monkeypatch.setattr(main.store, "get_api_token_by_hash", lambda x: doc if x == h else None)
    monkeypatch.setattr(main.store, "touch_api_token_last_used", lambda tid: None)
    monkeypatch.setattr(main.store, "record_api_token_failure", lambda k, w: 1)
    monkeypatch.setattr(main.store, "api_token_failure_count", lambda k, w: 0)
    monkeypatch.setattr(main.store, "api_token_creators_active", lambda tok: True)
    monkeypatch.setattr(main.store, "add_audit", lambda *a, **k: True)
    return {"Authorization": "Bearer wq_ci"}


def _feature(monkeypatch, running=()):
    from api.routes import code_coverage as routes
    monkeypatch.setattr(main.store, "get_feature",
                        lambda fid: {"id": fid, "project_id": "p1", "jira_keys": ["FD-1"]})
    monkeypatch.setattr(routes, "_implementation_repo_docs", lambda pid, ids=None: [{"_id": "r1"}])
    monkeypatch.setattr(main.store, "feature_running_jobs", lambda fid, pid=None: list(running))
    started = []
    monkeypatch.setattr(routes, "launch_job", lambda *a, **k: started.append(a) or "j1")
    return started


def test_an_editor_token_needs_analysis_run_for_a_ticket_branch_check(monkeypatch):
    started = _feature(monkeypatch)
    assert client.post("/api/features/f1/ticket-branches",
                       headers=_token(monkeypatch, [])).status_code == 403
    r = client.post("/api/features/f1/ticket-branches",
                    headers=_token(monkeypatch, ["analysis:run"]))
    assert r.status_code == 200, r.text
    assert len(started) == 1


def test_a_second_check_of_the_same_feature_is_refused_while_one_runs(monkeypatch):
    started = _feature(monkeypatch, running=[{"id": "j0", "type": "ticket_branches"}])
    r = client.post("/api/features/f1/ticket-branches",
                    headers=_token(monkeypatch, ["analysis:run"]))
    assert r.status_code == 409 and "j0" in r.text
    assert started == []


def test_another_kind_of_running_job_does_not_block_a_check(monkeypatch):
    started = _feature(monkeypatch, running=[{"id": "j0", "type": "codeanalysis"}])
    r = client.post("/api/features/f1/ticket-branches",
                    headers=_token(monkeypatch, ["analysis:run"]))
    assert r.status_code == 200 and len(started) == 1


def test_auto_review_does_not_start_a_second_review_of_a_feature(monkeypatch):
    from workers import generation as g
    monkeypatch.setattr(g, "AUTO_REVIEW", True)
    monkeypatch.setattr(g.store, "get_feature", lambda fid: {"id": fid, "project_id": "p1"})
    monkeypatch.setattr(g.store, "feature_test_case_ids", lambda fid: ["c1"])
    monkeypatch.setattr(g.store, "get_code_index", lambda rid: {"chunks": 1})
    monkeypatch.setattr("core.deps._implementation_repo_docs", lambda pid, ids=None: [{"_id": "r1"}])
    monkeypatch.setattr(g.store, "feature_running_jobs", lambda fid, pid=None: [
        {"type": "codeanalysis", "this_feature": True}])
    monkeypatch.setattr(g, "launch_job", lambda *a, **k: pytest.fail("started a second review"))
    assert g._auto_review_new_feature("f1") is None


# ---- 5: changed test cases are judged again ----------------------------------------------

def test_a_settled_result_is_judged_again_when_the_test_cases_changed():
    from workers.code_coverage_worker import _unchanged
    prev = {"status": "done", "error": "", "cases_fp": "old"}
    assert _unchanged(prev, "changed", "old", same_code=True) is True
    assert _unchanged(prev, "changed", "new", same_code=True) is False     # cases edited
    assert _unchanged(prev, "changed", "old", same_code=False) is False    # code moved
    assert _unchanged(prev, "all", "old", same_code=True) is False         # Re-judge all
    assert _unchanged(prev, "failed", "new", same_code=False) is True      # retry failed only
    assert _unchanged({**prev, "error": "LLM unreachable"}, "failed", "old", True) is False


def test_the_cases_signature_follows_case_ids_and_text(monkeypatch):
    from bson import ObjectId

    from workers import code_coverage_worker as w
    a, b = str(ObjectId()), str(ObjectId())
    docs = {a: {"_id": ObjectId(a), "title": "Upload a CSV"},
            b: {"_id": ObjectId(b), "title": "Map columns"}}

    class Cases:
        def find(self, q, projection=None):
            return [docs[str(i)] for i in q["_id"]["$in"] if str(i) in docs]
    monkeypatch.setattr(w.store, "cases", Cases())
    ids = [a]
    monkeypatch.setattr(w.store, "feature_test_case_ids", lambda fid: list(ids))
    one = w._cases_signature("f1")
    assert w._cases_signature("f1") == one                  # stable
    ids.append(b)
    two = w._cases_signature("f1")
    assert two != one                                          # a case added
    docs[b]["title"] = "Map and validate columns"
    assert w._cases_signature("f1") != two                   # a case edited


# ---- 6: the head of a branch more than 300 commits ahead ---------------------------------

def test_compare_reads_the_real_head_when_the_commit_list_is_cut_off(monkeypatch):
    def fake_get(self, path, params=None):
        if "/compare/" in path:
            page = params["page"]
            return {"total_commits": 450, "ahead_by": 450, "behind_by": 0, "files": [],
                    "commits": [{"sha": f"c{(page - 1) * 100 + i}", "parents": [{}]}
                                for i in range(100)]}
        assert path.endswith("/commits/feature/FD-1")
        return {"sha": "real-head"}
    monkeypatch.setattr(github.GitHub, "_get", fake_get)
    out = github.GitHub("t").compare("o", "n", "main", "feature/FD-1")
    assert len(out["commits"]) == 300 and out["head_sha"] == "real-head"


def test_compare_uses_the_last_commit_when_all_were_read(monkeypatch):
    monkeypatch.setattr(github.GitHub, "_get", lambda self, path, params=None: {
        "total_commits": 2, "ahead_by": 2, "behind_by": 0, "files": [],
        "commits": [{"sha": "a", "parents": [{}]}, {"sha": "b", "parents": [{}]}]})
    assert github.GitHub("t").compare("o", "n", "main", "x")["head_sha"] == "b"


# ---- 7: GitLab commits carry their parents and full message ------------------------------

def test_gitlab_commits_carry_parents_and_the_full_message(monkeypatch):
    monkeypatch.setattr(gitlab.GitLab, "_get", lambda self, path, params=None: [
        {"id": "m1", "title": "Merge branch 'FD-1-x' into 'main'",
         "message": "Merge branch 'FD-1-x' into 'main'\n\nSee merge request !4",
         "parent_ids": ["p1", "p2"]},
        {"id": "c1", "title": "Add upload", "message": "Add upload\n\nRefs FD-1",
         "parent_ids": ["p1"]}])
    out = gitlab.GitLab("t").list_commits("g/p", "2026-01-01T00:00:00Z")
    assert [len(c["parents"]) for c in out] == [2, 1]
    assert "FD-1" in out[1]["commit"]["message"]


# ---- 8: a hand-typed feature key that isn't a Jira key -----------------------------------

def test_a_free_text_feature_key_is_not_treated_as_a_ticket():
    assert cov.feature_ticket_keys({"key": "Payments"}) == []
    assert cov.feature_ticket_keys({"key": "fd-12", "jira_keys": ["checkout v2", "FD-9"]}) == \
        ["FD-9", "FD-12"]


# ---- 10: how much of the code a review read ----------------------------------------------

def test_the_feature_report_says_how_many_code_windows_were_read(monkeypatch):
    from store import Store
    s = Store.__new__(Store)
    monkeypatch.setattr(Store, "feature_test_case_ids", lambda self, fid: ["c1"])
    monkeypatch.setattr(Store, "list_prs", lambda self, **k: [])
    monkeypatch.setattr(Store, "list_branch_coverage", lambda self, fid: [])
    monkeypatch.setattr(Store, "get_code_coverage", lambda self, fid: {
        "refs": ["main"], "result": {"cases": [], "grounding": {"windows_swept": 16,
                                                                 "windows_total": 64}}})
    row = s.feature_coverage_report("f1")["code_analysis"]
    assert row["windows_swept"] == 16 and row["windows_total"] == 64
