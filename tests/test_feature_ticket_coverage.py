"""Coverage for a feature linked to a Jira ticket.

A feature generated from ticket FD-1368 stores the key in `jira_keys`, but its epic `key`
and PR match tag are empty, so before this change no PR could ever link to it and its
coverage stayed at 0%. Covered here:
  * the ticket keys a feature is linked to, and whole-word matching of a key;
  * a PR links to the feature when its title, description OR branch name has the key;
  * the coverage report combines linked PRs, ticket branches and the code analysis of main;
  * commit listing pages (it used to fail with "unexpected keyword argument 'pages'").

In-memory fakes, no MongoDB.
"""
from bson import ObjectId

import coverage as cov
import github
from store import Store

C1, C2, C3, C4 = (str(ObjectId()) for _ in range(4))


class _FakeCollection:
    def __init__(self, docs=None):
        self.docs = docs or []

    def find(self, query=None, projection=None):
        return [d for d in self.docs
                if all(d.get(k) == v for k, v in (query or {}).items())]

    def find_one(self, query=None, projection=None, **kw):
        m = self.find(query)
        return m[0] if m else None


# ---------------------------------------------------------------- ticket keys and matching

def test_ticket_keys_come_from_jira_keys_and_the_epic_key_without_duplicates():
    f = {"jira_keys": ["fd-1368", "FD-1370"], "key": "FD-1368"}
    assert cov.feature_ticket_keys(f) == ["FD-1368", "FD-1370"]


def test_a_feature_with_no_ticket_has_no_keys():
    assert cov.feature_ticket_keys({"jira_keys": [], "key": None}) == []
    assert cov.feature_ticket_keys(None) == []


def test_a_key_matches_as_a_whole_word_only():
    for text in ("FD-1368: fix", "[FD-1368] fix", "fix/FD-1368-qa", "fd-1368", "FD-1368-qa2"):
        assert cov.contains_token(text, "FD-1368"), text
    for text in ("FD-13680", "XFD-1368", "FD-136", ""):
        assert not cov.contains_token(text, "FD-1368"), text


def test_branch_ticket_key_returns_the_matching_key():
    assert cov.branch_ticket_key("FD-1368-qa", ["FD-1200", "FD-1368"]) == "FD-1368"
    assert cov.branch_ticket_key("release/fd-1338-1340", ["FD-1368"]) is None


# ---------------------------------------------------------------- PR to feature linking

class _MapStore:
    def feature_by_epic(self, project_id, key):
        return None

    def features_with_match_key(self, project_id):
        return []

    def features_with_ticket_keys(self, project_id):
        return [("f1", ["FD-1368"])]


def _map(pr):
    return cov.map_pr_to_feature(_MapStore(), None, pr, "p1")


def test_a_pr_with_the_ticket_in_its_title_links_to_the_feature():
    assert _map({"title": "FD-1368: one History list", "body": ""}) == ("f1", 1.0, "ticket:FD-1368")


def test_a_pr_from_a_branch_named_after_the_ticket_links_to_the_feature():
    pr = {"title": "QA round 2 fixes", "body": "", "head_ref": "FD-1368-qa"}
    assert _map(pr) == ("f1", 1.0, "ticket:FD-1368")


def test_a_pr_for_another_ticket_stays_unmapped():
    assert _map({"title": "FD-13680: other", "body": "", "head_ref": "fix/FD-1360"})[0] is None


def test_the_match_tag_also_applies_to_the_branch_name():
    class S(_MapStore):
        def features_with_match_key(self, project_id):
            return [("f2", "HOLDS")]

        def features_with_ticket_keys(self, project_id):
            return []
    pr = {"title": "tidy up", "body": "", "head_ref": "feature/holds-v2"}
    assert cov.map_pr_to_feature(S(), None, pr, "p1") == ("f2", 1.0, "tag:HOLDS")


# ---------------------------------------------------------------- combined coverage report

def _report_store(cases, pr_covers=(), branches=(), code=None):
    s = Store.__new__(Store)
    s.feature_test_case_ids = lambda fid: list(cases)
    s.list_prs = lambda feature_id=None: [
        {"id": f"pr{i}", "number": i, "title": f"PR {i}", "repo_id": "r1"}
        for i in range(len(pr_covers))]
    s.coverage = _FakeCollection([{"pr_id": f"pr{i}", "covered": c}
                                  for i, c in enumerate(pr_covers)])
    s.cases = _FakeCollection([])
    s.list_branch_coverage = lambda fid: list(branches)
    s.get_code_coverage = lambda fid: code
    return s


def test_report_counts_a_case_once_whichever_source_covers_it():
    s = _report_store(
        [C1, C2, C3, C4],
        pr_covers=[[{"test_case_id": C1, "status": "covered"}]],
        branches=[{"branch": "FD-1368", "status": "done", "ahead_by": 84,
                   "covered": [{"test_case_id": C1, "status": "covered"},
                               {"test_case_id": C2, "status": "covered"},
                               {"test_case_id": C4, "status": "partial"}]}],
        code={"refs": ["divya-da/flynt@main"], "repos": ["divya-da/flynt"], "updated_at": 1.0,
              "result": {"cases": [{"test_case_id": C3, "status": "covered"},
                                   {"test_case_id": C4, "status": "uncovered"}]}})
    rep = s.feature_coverage_report("f1")
    assert rep["covered"] == 3            # C1 (PR + branch), C2 (branch), C3 (main)
    assert rep["partial"] == 1            # C4: partial on the branch, uncovered on main
    assert rep["coverage_pct"] == 75.0
    assert rep["branches"][0]["covered_count"] == 2
    assert rep["code_analysis"]["refs"] == ["divya-da/flynt@main"]
    assert rep["code_analysis"]["covered_count"] == 1


def test_code_on_main_alone_gives_coverage_when_nothing_is_linked():
    s = _report_store([C1, C2], code={"refs": [], "repos": ["r"], "updated_at": 1.0,
                                      "result": {"cases": [{"test_case_id": C1, "status": "covered"}]}})
    rep = s.feature_coverage_report("f1")
    assert rep["coverage_pct"] == 50.0 and rep["pr_count"] == 0 and rep["branches"] == []


def test_a_merged_branch_adds_nothing():
    s = _report_store([C1], branches=[{"branch": "FD-1368-qa", "status": "merged", "covered": []}])
    rep = s.feature_coverage_report("f1")
    assert rep["covered"] == 0 and rep["branches"][0]["status"] == "merged"


# ---------------------------------------------------------------- commit paging

def test_list_commits_accepts_pages_and_follows_them(monkeypatch):
    calls = []

    def fake_get(self, path, params=None):
        calls.append(params["page"])
        return [{"sha": f"{params['page']}-{i}"} for i in range(100 if params["page"] < 3 else 7)]

    monkeypatch.setattr(github.GitHub, "_get", fake_get)
    out = github.GitHub("t").list_commits("o", "n", "2026-01-01T00:00:00Z",
                                          per_page=100, ref="FD-1368", pages=5)
    assert len(out) == 207 and calls == [1, 2, 3]


def test_repo_list_commits_no_longer_breaks_on_pages(monkeypatch):
    from core import deps
    monkeypatch.setattr(github.GitHub, "_get", lambda self, path, params=None: [{"sha": "a"}])
    monkeypatch.setattr(deps, "_provider_client", lambda repo: ("github", github.GitHub("t")))
    assert deps._repo_list_commits({"owner": "o", "name": "n"}, "2026-01-01T00:00:00Z",
                                   ref="FD-1368", per_page=100, pages=5) == [{"sha": "a"}]


# ---------------------------------------------------------------- branch commits

def test_a_branch_is_judged_on_its_ticket_commits_with_the_newest_change_kept(monkeypatch):
    from workers import code_coverage_worker as w
    files = {
        "a1": [{"filename": "lib/history.dart", "patch": "old"}],
        "b2": [{"filename": "functions/emails.js", "patch": "other work"}],
        "c3": [{"filename": "lib/history.dart", "patch": "new"},
               {"filename": "lib/run_page.dart", "patch": "x"}],
    }
    monkeypatch.setattr(w, "_repo_get_commit", lambda repo, sha, max_files=300, patch_chars=0: files[sha])
    commits = [{"sha": "a1", "message": "FD-1368: history list"},
               {"sha": "b2", "message": "Merge main: email templates"},
               {"sha": "c3", "message": "FD-1368: run page"}]
    out, own = w._ticket_commit_files({}, commits, "FD-1368")
    assert own == 2
    assert {f["filename"]: f["patch"] for f in out} == {
        "lib/history.dart": "new", "lib/run_page.dart": "x"}


def test_a_branch_with_no_ticket_commits_is_judged_on_all_of_them(monkeypatch):
    from workers import code_coverage_worker as w
    monkeypatch.setattr(w, "_repo_get_commit",
                        lambda repo, sha, max_files=300, patch_chars=0: [{"filename": f"{sha}.js"}])
    out, own = w._ticket_commit_files({}, [{"sha": "a", "message": "wip"},
                                            {"sha": "b", "message": "more"}], "FD-1368")
    assert own == 0 and sorted(f["filename"] for f in out) == ["a.js", "b.js"]


def test_merge_commits_never_count_even_when_they_name_the_ticket(monkeypatch):
    from workers import code_coverage_worker as w
    monkeypatch.setattr(w, "_repo_get_commit",
                        lambda repo, sha, max_files=300, patch_chars=0: [{"filename": f"{sha}.js"}])
    commits = [{"sha": "m", "message": "Merge remote-tracking branch 'origin/staging' into FD-1368",
                "merge": True},
               {"sha": "a", "message": "FD-1368: history list"}]
    out, own = w._ticket_commit_files({}, commits, "FD-1368")
    assert own == 1 and [f["filename"] for f in out] == ["a.js"]


def test_merged_ticket_commits_on_the_default_branch_are_judged(monkeypatch):
    from workers import code_coverage_worker as w
    saved = {}
    monkeypatch.setattr(w, "_repo_list_commits", lambda repo, since, ref="", per_page=100, pages=10: [
        {"sha": "c3", "commit": {"message": "FD-1400: other"}, "parents": [{}]},
        {"sha": "c2", "commit": {"message": "Merge pull request #9 from FD-1368"}, "parents": [{}, {}]},
        {"sha": "c1", "commit": {"message": "FD-1368: history list"}, "parents": [{}]},
    ])
    monkeypatch.setattr(w, "_repo_get_commit",
                        lambda repo, sha, max_files=300, patch_chars=0: [{"filename": f"lib/{sha}.dart"}])
    monkeypatch.setattr(w, "_diff_coverage", lambda doc, files, fid: {
        "covered": [{"test_case_id": "x", "status": "covered"}], "dev_test_files": [], "notice": ""})
    monkeypatch.setattr(w.store, "save_branch_coverage",
                        lambda fid, rid, branch, doc: saved.update({branch: doc}))
    out = w._judge_default_branch("f1", {"project_id": "p1"},
                                  {"id": "r1", "full_name": "o/n"}, "main", ["FD-1368"], [])
    assert out == {"branch": "main", "status": "done", "covered": 1}
    assert saved["main"]["ticket_commits"] == 1
    assert saved["main"]["changed_files"] == ["lib/c1.dart"]
    assert saved["main"]["kind"] == "default"


# ---------------------------------------------------------------- epics and their child tickets
EPIC_FEATURE = {"id": "f1", "jira_keys": ["FD-1286"], "key": "FD-1286",
                "ticket_children": {"FD-1286": ["FD-1289", "fd-1292", "FD-1286", "FD-1289"]}}


def test_child_keys_exclude_the_features_own_keys_and_duplicates():
    assert cov.feature_child_keys(EPIC_FEATURE) == ["FD-1289", "FD-1292"]
    assert cov.feature_all_ticket_keys(EPIC_FEATURE) == ["FD-1286", "FD-1289", "FD-1292"]
    assert cov.feature_child_keys({"jira_keys": ["FD-1"]}) == []


class _EpicStore(_MapStore):
    def features_with_ticket_keys(self, project_id):
        return [("f1", ["FD-1286"])]

    def features_with_child_ticket_keys(self, project_id):
        return [("f1", [("FD-1289", "FD-1286"), ("FD-1292", "FD-1286")])]


def test_a_pr_whose_branch_names_a_child_ticket_links_to_the_epic_feature():
    pr = {"title": "Release/fd 1289 imports", "body": "",
          "head_ref": "release/fd-1289-1290-imports"}
    assert cov.map_pr_to_feature(_EpicStore(), None, pr, "p1") == (
        "f1", 1.0, "ticket:FD-1289->epic:FD-1286")


def test_a_feature_made_from_the_child_ticket_itself_wins_over_the_epic():
    class S(_EpicStore):
        def features_with_ticket_keys(self, project_id):
            return [("f2", ["FD-1292"])]
    pr = {"title": "FD-1292: add a lead by hand", "body": "", "head_ref": "FD-1292"}
    assert cov.map_pr_to_feature(S(), None, pr, "p1") == ("f2", 1.0, "ticket:FD-1292")


def test_commits_naming_any_child_ticket_count_on_main(monkeypatch):
    import workers.code_coverage_worker as w
    files = {"a": [{"filename": "lib/a.dart"}], "b": [{"filename": "lib/b.dart"}],
             "c": [{"filename": "lib/c.dart"}]}
    monkeypatch.setattr(w, "_repo_get_commit", lambda repo, sha, max_files=300, patch_chars=0: files[sha])
    commits = [{"sha": "a", "message": "FD-1289: import"}, {"sha": "b", "message": "FD-1292 manual"},
               {"sha": "c", "message": "unrelated"}]
    out, own = w._ticket_commit_files({}, commits, ["FD-1286", "FD-1289", "FD-1292"])
    assert own == 2
    assert sorted(f["filename"] for f in out) == ["lib/a.dart", "lib/b.dart"]


def test_epic_children_reads_stories_then_their_sub_tasks():
    import jira as jira_mod

    class J(jira_mod.Jira):
        def __init__(self):
            self.queries = []

        def search(self, jql, fields, limit=500):
            self.queries.append(jql)
            if jql.startswith("key in"):
                return [{"key": "FD-1286", "fields": {"issuetype": {"name": "Epic", "hierarchyLevel": 1}}},
                        {"key": "FD-7", "fields": {"issuetype": {"name": "Story", "hierarchyLevel": 0}}}]
            if jql == "parent in (FD-1286)":
                return [{"key": "FD-1289"}, {"key": "FD-1292"}]
            if jql == "parent in (FD-1289,FD-1292)":
                return [{"key": "FD-1300"}]
            return []

    assert J().epic_children(["fd-1286", "FD-7"]) == {"FD-1286": ["FD-1289", "FD-1292", "FD-1300"]}


def test_a_jira_failure_keeps_the_child_tickets_found_before():
    saved = []

    class S:
        def set_feature_ticket_children(self, fid, children):
            saved.append(children)

    class Broken:
        def ok(self):
            return True

        def epic_children(self, keys):
            raise RuntimeError("Jira is down")

    f = dict(EPIC_FEATURE)
    assert cov.refresh_ticket_children(S(), f, Broken()) == EPIC_FEATURE["ticket_children"]
    assert saved == []

    class Works(Broken):
        def epic_children(self, keys):
            return {"FD-1286": ["FD-1289"]}
    assert cov.refresh_ticket_children(S(), f, Works()) == {"FD-1286": ["FD-1289"]}
    assert saved == [{"FD-1286": ["FD-1289"]}] and f["ticket_children"] == {"FD-1286": ["FD-1289"]}


# ---------------------------------------------------------------- re-runs pick up where they left off
def _main_commits(monkeypatch, w, judged):
    monkeypatch.setattr(w, "_repo_list_commits", lambda repo, since, ref="", per_page=100, pages=10: [
        {"sha": "c1", "commit": {"message": "FD-1368: history list"}, "parents": [{}]}])
    monkeypatch.setattr(w, "_repo_get_commit",
                        lambda repo, sha, max_files=300, patch_chars=0: [{"filename": "lib/a.dart"}])

    def judge(doc, files, fid):
        judged.append(doc["head_ref"])
        return {"covered": [], "dev_test_files": [], "notice": ""}
    monkeypatch.setattr(w, "_diff_coverage", judge)
    monkeypatch.setattr(w.store, "save_branch_coverage", lambda fid, rid, branch, doc: None)


def test_main_is_not_judged_again_when_its_ticket_commits_are_unchanged(monkeypatch):
    from workers import code_coverage_worker as w
    judged = []
    _main_commits(monkeypatch, w, judged)
    args = ("f1", {"project_id": "p1"}, {"id": "r1", "full_name": "o/n"}, "main", ["FD-1368"], [])
    ok = {"status": "done", "error": "", "ticket_shas": ["c1"]}
    assert w._judge_default_branch(*args, prev=ok, mode="changed")["status"] == "unchanged"
    assert judged == []
    # A run whose model calls failed is redone, and so is one with new ticket commits.
    w._judge_default_branch(*args, prev={**ok, "error": "LLM unreachable"}, mode="changed")
    w._judge_default_branch(*args, prev={**ok, "ticket_shas": ["c0"]}, mode="changed")
    w._judge_default_branch(*args, prev=ok, mode="all")
    assert judged == ["main", "main", "main"]


def test_retry_failed_mode_keeps_new_commits_for_a_full_check(monkeypatch):
    from workers import code_coverage_worker as w
    judged = []
    _main_commits(monkeypatch, w, judged)
    args = ("f1", {"project_id": "p1"}, {"id": "r1", "full_name": "o/n"}, "main", ["FD-1368"], [])
    out = w._judge_default_branch(*args, prev={"status": "done", "error": "", "ticket_shas": ["c0"]},
                                  mode="failed")
    assert out["status"] == "unchanged" and judged == []


def test_settled_means_judged_without_a_model_error():
    from workers import code_coverage_worker as w
    assert w._settled({"status": "done", "error": ""})
    assert w._settled({"status": "merged"})
    assert not w._settled({"status": "done", "error": "verify batches failed"})
    assert not w._settled({"status": "failed", "error": ""})
    assert not w._settled(None)


def test_a_dropped_connection_is_retried_and_a_bad_request_is_not(monkeypatch):
    import httpx
    import llm as llm_mod
    monkeypatch.setattr(llm_mod, "TRANSIENT_RETRY_WAITS", (0, 0))
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    calls = []

    class L(llm_mod.LLM):
        def __init__(self):
            self.provider = "anthropic"

        def _raw_chat(self, *a, **k):
            calls.append(1)
            if len(calls) < 3:
                raise httpx.ConnectError("[Errno 101] Network is unreachable")
            return '{"ok": true}'

    assert L().chat_json("s", "u") == {"ok": True}
    assert len(calls) == 3

    req = httpx.Request("POST", "https://x")
    assert llm_mod._is_transient(httpx.HTTPStatusError("busy", request=req,
                                                       response=httpx.Response(529, request=req)))
    assert not llm_mod._is_transient(httpx.HTTPStatusError("bad", request=req,
                                                           response=httpx.Response(401, request=req)))
    assert not llm_mod._is_transient(RuntimeError("credit balance is too low"))
