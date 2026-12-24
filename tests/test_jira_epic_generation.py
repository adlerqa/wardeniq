"""Reading a Jira epic's tickets for test generation (no network: httpx.get is faked)."""
import httpx
import pytest

import jira
from api.routes import features as feature_routes
from core import deps, state


def _resp(data, status=200, headers=None):
    return httpx.Response(status, json=data, headers=headers,
                          request=httpx.Request("GET", "https://x.atlassian.net"))


def _issue(key, summary="Do a thing", **fields):
    return {"key": key, "fields": {"summary": summary, "issuetype": {"name": "Story"}, **fields}}


def _doc(*blocks):
    return {"type": "doc", "content": list(blocks)}


def _para(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


@pytest.fixture
def client():
    return jira.Jira("https://x.atlassian.net", "me@x.com", "tok")


# ------------------------------------------------------------------ ADF -> text
def test_adf_keeps_headings_nested_lists_and_code():
    doc = _doc(
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Acceptance Criteria"}]},
        {"type": "bulletList", "content": [
            {"type": "listItem", "content": [_para("Login works"), {"type": "orderedList", "content": [
                {"type": "listItem", "content": [_para("with email")]}]}]},
            {"type": "listItem", "content": [_para("Bad password shows error")]}]},
        {"type": "codeBlock", "content": [{"type": "text", "text": '{"ok": true}'}]},
    )
    assert jira.adf_to_text(doc) == (
        "## Acceptance Criteria\n- Login works\n  1. with email\n- Bad password shows error\n"
        '```\n{"ok": true}\n```\n')


def test_adf_table_link_and_unknown_node():
    link = {"type": "text", "text": "spec", "marks": [{"type": "link", "attrs": {"href": "http://a/b"}}]}
    table = {"type": "table", "content": [{"type": "tableRow", "content": [
        {"type": "tableHeader", "content": [_para("Field")]},
        {"type": "tableHeader", "content": [_para("Max")]}]}]}
    weird = {"type": "somethingNew", "content": [_para("still here")]}
    out = jira.adf_to_text(_doc({"type": "paragraph", "content": [link]}, table, weird))
    assert "spec (http://a/b)" in out and "Field | Max" in out and "still here" in out


def test_adf_accepts_plain_string_and_empty():
    assert jira.adf_to_text("plain") == "plain"
    assert jira.adf_to_text(None) == ""


# ------------------------------------------------------------------ ticket text
def test_issue_text_has_header_acceptance_links_and_comments():
    issue = _issue("PAY-2", "Pay by card", description=_doc(_para("Customer pays.")),
                   customfield_10100=_doc(_para("Declined card shows an error")),
                   status={"name": "In Progress"}, labels=["payments"],
                   issuelinks=[{"type": {"outward": "blocks", "inward": "is blocked by"},
                                "outwardIssue": {"key": "PAY-9", "fields": {"summary": "Refunds"}}}],
                   comment={"comments": [{"author": {"displayName": "Asha"}, "body": _doc(_para("Cap is 5k"))}]})
    text = jira.issue_to_text(issue, ac_field="customfield_10100")
    assert text.startswith("### Jira: PAY-2 (Story) — Pay by card")
    assert "Status: In Progress" in text and "Labels: payments" in text
    assert "Acceptance criteria:\nDeclined card shows an error" in text
    assert "Linked: blocks PAY-9 — Refunds" in text
    assert "- Asha: Cap is 5k" in text


# ------------------------------------------------------------------ client
def test_search_follows_next_page_token_until_last_page(client, monkeypatch):
    pages = [{"issues": [_issue("A-1")], "nextPageToken": "t2"}, {"issues": [_issue("A-2")]}]
    seen = []

    def fake_get(url, headers, params=None, timeout=None):
        seen.append(dict(params))
        return _resp(pages[len(seen) - 1])

    monkeypatch.setattr(httpx, "get", fake_get)
    assert [i["key"] for i in client.search("project = A", "summary")] == ["A-1", "A-2"]
    assert "nextPageToken" not in seen[0] and seen[1]["nextPageToken"] == "t2"
    assert seen[0]["fields"] == "summary"


def test_get_retries_after_429_then_gives_up(client, monkeypatch):
    monkeypatch.setattr(jira.time, "sleep", lambda s: None)
    calls = []

    def fake_get(url, headers, params=None, timeout=None):
        calls.append(url)
        return _resp({}, 429, {"Retry-After": "0"})

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(httpx.HTTPStatusError):
        client._get("/rest/api/3/field")
    assert len(calls) == 4


def _typed(key, kind, summary="Do a thing", hierarchy=0, **fields):
    return {"key": key, "fields": {"summary": summary, "issuetype": {"name": kind, "hierarchyLevel": hierarchy},
                                   **fields}}


class FakeJira:
    """Answers the JQL the client sends from a table; anything else fails the test."""

    def __init__(self, answers):
        self.answers, self.jqls = answers, []

    def __call__(self, url, headers, params=None, timeout=None):
        if url.endswith("/field"):
            return _resp([{"id": "customfield_10100", "custom": True, "name": "Acceptance Criteria"}])
        self.jqls.append(params["jql"])
        answer = self.answers[params["jql"]]
        return _resp({"errorMessages": ["bad"]}, 400) if answer == 400 else _resp({"issues": answer})


def test_collect_tickets_falls_back_to_epic_link_and_reads_subtasks(client, monkeypatch):
    fake = FakeJira({
        "key in (EP-1)": [_typed("EP-1", "Epic", hierarchy=1)],
        "parent in (EP-1)": 400,                                    # classic project
        '"Epic Link" in (EP-1)': [_typed("EP-2", "Story")],
        "parent in (EP-2)": [_typed("EP-3", "Sub-task", hierarchy=-1)],
    })
    monkeypatch.setattr(httpx, "get", fake)
    assert [k for k, _ in client.collect_tickets(["EP-1"])] == ["EP-1", "EP-2", "EP-3"]


def test_a_single_story_brings_itself_and_its_subtasks_but_no_epic(client, monkeypatch):
    fake = FakeJira({
        "key in (EP-2)": [_typed("EP-2", "Story")],
        "parent in (EP-2)": [_typed("EP-3", "Sub-task", hierarchy=-1)],
    })
    monkeypatch.setattr(httpx, "get", fake)
    assert [k for k, _ in client.collect_tickets(["EP-2"])] == ["EP-2", "EP-3"]
    assert not any("Epic Link" in j for j in fake.jqls)       # no epic was picked, so no child search


def test_picking_an_epic_and_one_of_its_stories_reads_the_story_once(client, monkeypatch):
    fake = FakeJira({
        "key in (EP-1,EP-2)": [_typed("EP-1", "Epic", hierarchy=1), _typed("EP-2", "Story")],
        "parent in (EP-1)": [_typed("EP-2", "Story"), _typed("EP-4", "Bug")],
        "parent in (EP-2,EP-2,EP-4)": [_typed("EP-3", "Sub-task", hierarchy=-1)],
    })
    monkeypatch.setattr(httpx, "get", fake)
    assert [k for k, _ in client.collect_tickets(["EP-1", "EP-2"])] == ["EP-1", "EP-2", "EP-4", "EP-3"]


def test_tickets_come_back_in_the_order_picked_and_missing_ones_are_left_out(client, monkeypatch):
    fake = FakeJira({
        "key in (EP-9,EP-2,EP-5)": [_typed("EP-2", "Story"), _typed("EP-9", "Task")],   # EP-5 is gone
        "parent in (EP-9,EP-2)": [],
    })
    monkeypatch.setattr(httpx, "get", fake)
    assert [k for k, _ in client.collect_tickets(["EP-9", "EP-2", "EP-5"])] == ["EP-9", "EP-2"]


def test_collect_tickets_rejects_a_non_key(client):
    with pytest.raises(ValueError):
        client.collect_tickets(['EP-1" OR project = SECRET'])


def test_the_ticket_picker_lists_everything_but_subtasks(client, monkeypatch):
    fake = FakeJira({'project = "EP" AND issuetype not in subTaskIssueTypes() ORDER BY updated DESC': [
        _typed("EP-1", "Epic", "Cart", hierarchy=1),
        _typed("EP-2", "Story", "Add item", parent={"key": "EP-1", "fields": {"summary": "Cart"}})]})
    monkeypatch.setattr(httpx, "get", fake)
    assert [(t["key"], t["issue_type"], t["parent_key"]) for t in client.list_pickable_tickets("EP")] == [
        ("EP-1", "Epic", ""), ("EP-2", "Story", "EP-1")]


# ------------------------------------------------------------------ indexing + project check
def test_chunks_label_each_ticket_separately(monkeypatch):
    monkeypatch.setattr(state, "embedder", type("E", (), {"embed": lambda self, t: [0.0]})())
    parts = ["### Document: prd.md\nLogin spec", "### Jira: EP-2 (Story) — Pay\nbody", "### Jira: EP-3 (Bug) — X\nbody"]
    chunks = deps.chunks_for_index(parts, ["prd.md", "jira:EP-2", "jira:EP-3"])
    assert [c["source"] for c in chunks] == ["prd.md", "jira:EP-2", "jira:EP-3"]
    assert [c["chunk_index"] for c in chunks] == [0, 1, 2]


@pytest.mark.parametrize("keys, project_key", [
    (["OTHER-5"], "EP"), ([], "EP"), (["EP-5"], ""), (["EP-5", "OTHER-1"], "EP"),
    (["EP-5 OR 1=1"], "EP"), ([f"EP-{n}" for n in range(1, 102)], "EP")])
def test_tickets_must_belong_to_the_linked_jira_project(monkeypatch, keys, project_key):
    monkeypatch.setattr(feature_routes, "jira_client", lambda: jira.Jira("https://x", "a@b.c", "t"))
    monkeypatch.setattr(feature_routes.store, "get_project", lambda pid: {"jira_project_key": project_key})
    with pytest.raises(feature_routes.HTTPException) as e:
        feature_routes._check_jira_keys("p1", keys)
    assert e.value.status_code == 400


def test_matching_tickets_pass(monkeypatch):
    monkeypatch.setattr(feature_routes, "jira_client", lambda: jira.Jira("https://x", "a@b.c", "t"))
    monkeypatch.setattr(feature_routes.store, "get_project", lambda pid: {"jira_project_key": "EP"})
    feature_routes._check_jira_keys("p1", ["EP-5", "EP-6"])


def test_the_form_picks_the_tickets_else_the_epic_else_what_the_last_version_used():
    assert feature_routes._jira_keys([" ep-2", "EP-3", "EP-2", ""], ["EP-1"]) == ["EP-2", "EP-3"]
    assert feature_routes._jira_keys([], ["EP-1"]) == ["EP-1"]
    assert feature_routes._jira_keys(None, []) == []


# ------------------------------------------------------------------ _gather_external
class _Epic:
    def __init__(self, tickets=None, boom=None):
        self.tickets, self.boom = tickets or [], boom

    def collect_tickets(self, keys, comments=False):
        if self.boom:
            raise self.boom
        return self.tickets


def test_gather_adds_one_part_and_source_per_ticket(monkeypatch):
    monkeypatch.setattr(deps, "jira_client", lambda: _Epic([("EP-1", "### Jira: EP-1 (Epic) — A"),
                                                           ("EP-2", "### Jira: EP-2 (Story) — B")]))
    parts, sources = ["### Pasted requirement\nhi"], ["pasted"]
    _, warnings = deps._gather_external(parts, sources, jira_keys=["EP-1"])
    assert sources == ["pasted", "jira:EP-1", "jira:EP-2"] and len(parts) == 3 and not warnings


def test_gather_turns_a_jira_failure_into_a_warning(monkeypatch):
    monkeypatch.setattr(deps, "jira_client", lambda: _Epic(boom=RuntimeError("401")))
    parts, sources = [], []
    _, warnings = deps._gather_external(parts, sources, jira_keys=["EP-1"])
    assert not parts and "EP-1" in warnings[0] and "401" in warnings[0]


def test_gather_warns_about_a_picked_ticket_that_could_not_be_read(monkeypatch):
    monkeypatch.setattr(deps, "jira_client", lambda: _Epic([("EP-2", "### Jira: EP-2 (Story) — B")]))
    parts, sources = [], []
    _, warnings = deps._gather_external(parts, sources, jira_keys=["EP-2", "EP-7"])
    assert sources == ["jira:EP-2"] and "EP-7" in warnings[0] and "EP-2" not in warnings[0]


# ------------------------------------------------------------------ bad credentials
def test_project_list_reports_rejected_credentials(monkeypatch):
    from api.routes import jira_atlassian as routes

    class Rejected(jira.Jira):
        def myself(self):
            raise httpx.HTTPStatusError("401", request=httpx.Request("GET", "https://x"),
                                        response=httpx.Response(401))

    monkeypatch.setattr(routes, "jira_client", lambda: Rejected("https://x", "a@b.c", "bad"))
    with pytest.raises(routes.HTTPException) as e:
        routes.list_accessible_jira_projects()
    assert "authentication failed" in e.value.detail


# ------------------------------------------------------------------ new version from tickets
def test_new_version_from_tickets_retires_cases_that_assert_an_api_or_status(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from tests.test_malformed_llm_json import _FakeStore

    class Store(_FakeStore):
        def feature_test_case_ids(self, fid):
            return ["api", "code", "ok"]

        def cases_brief(self, ids):
            return [
                {"id": "api", "title": "Retrieve all orders", "type": "api", "steps": []},
                {"id": "code", "title": "Eleventh unit refused", "type": "functional", "steps": [],
                 "metadata": {"expected_result": {"status_code": 400}}},
                {"id": "ok", "title": "Cart holds 20 lines", "type": "functional", "steps": [],
                 "metadata": {"expected_result": {"db_changes": []}}},
            ]

    store = Store()
    monkeypatch.setattr(feature_routes, "store", store)
    monkeypatch.setattr(feature_routes.state, "embedder", SimpleNamespace(embed=lambda t: [0.0]))
    monkeypatch.setattr(feature_routes, "_generate_feature_summary", lambda *a: "summary")
    monkeypatch.setattr(feature_routes, "current_llm", lambda: None)
    monkeypatch.setattr(feature_routes, "launch_job", lambda *a, **k: "job-1")
    monkeypatch.setattr(feature_routes, "_check_jira_keys", lambda pid, keys: None)
    monkeypatch.setattr(feature_routes.cov, "diff_versions",
                        lambda *a, **k: {"keep": ["api", "code", "ok"], "retire": []})

    def gather(parts, sources, **kw):
        parts.append("### Jira: EC-16 (Epic) — Cart")
        sources.append("jira:EC-16")
        return None, []

    monkeypatch.setattr(feature_routes, "_gather_external", gather)
    result = asyncio.run(feature_routes.new_version(
        "feature", text="", name="", key="EC-16", focus="", total=16, replace="false",
        confluence_url=[], confluence_children=True, figma_url=[],
        jira_tickets=True, jira_comments=False, jira_key=[], files=[]))
    assert [a[1] for a in store.associations] == ["ok"]
    assert {r["id"] for r in result["diff"]["retired"]} == {"api", "code"}
    assert all(r["reason"] for r in result["diff"]["retired"])


def test_new_version_re_reads_the_tickets_the_last_version_used(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from tests.test_malformed_llm_json import _FakeStore

    class Store(_FakeStore):
        def get_feature(self, fid):
            return {**super().get_feature(fid), "key": "EC-16", "jira_keys": ["EC-19", "EC-21"]}

    store, seen = Store(), {}
    monkeypatch.setattr(feature_routes, "store", store)
    monkeypatch.setattr(feature_routes.state, "embedder", SimpleNamespace(embed=lambda t: [0.0]))
    monkeypatch.setattr(feature_routes, "_generate_feature_summary", lambda *a: "summary")
    monkeypatch.setattr(feature_routes, "current_llm", lambda: None)
    monkeypatch.setattr(feature_routes, "launch_job", lambda *a, **k: "job-1")
    monkeypatch.setattr(feature_routes, "_check_jira_keys", lambda pid, keys: None)
    monkeypatch.setattr(feature_routes.cov, "diff_versions", lambda *a, **k: {"keep": ["c1"], "retire": []})

    def gather(parts, sources, **kw):
        seen.update(kw)
        parts.append("### Jira: EC-19 (Story) — Add")
        sources.append("jira:EC-19")
        return None, []

    monkeypatch.setattr(feature_routes, "_gather_external", gather)

    def new_version(picked):
        return asyncio.run(feature_routes.new_version(
            "feature", text="", name="", key="", focus="", total=16, replace="false",
            confluence_url=[], confluence_children=True, figma_url=[],
            jira_tickets=True, jira_comments=False, jira_key=picked, files=[]))

    new_version([])
    assert seen["jira_keys"] == ["EC-19", "EC-21"]            # same set as last time
    assert store.created[-1][1]["jira_keys"] == ["EC-19", "EC-21"]
    new_version(["EC-20"])
    assert seen["jira_keys"] == ["EC-20"]                      # a new pick replaces it
