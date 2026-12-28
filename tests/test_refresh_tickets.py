"""Refresh tickets: re-read a feature's Jira tickets, say what changed, and make the next
version (then check the tickets' branches and PRs) only when the tickets ask for something new."""
from types import SimpleNamespace

import pytest

import ticket_refresh as tr
from api.routes import features as feature_routes
from tests.test_malformed_llm_json import _FakeStore
from workers import generation


def _ticket(key, summary, body="", status="To Do", kind="Story", links=""):
    lines = [f"### Jira: {key} ({kind}) — {summary}", f"Status: {status}  Priority: Medium"]
    if body:
        lines.append("Description:\n" + body)
    if links:
        lines.append(links)
    return "\n".join(lines)


EPIC = _ticket("BK-1", "Gift cards", "Customers can buy and redeem gift cards.", kind="Epic")
BUY = _ticket("BK-2", "Buy a gift card", "A card costs 10 to 500.")
REDEEM = _ticket("BK-3", "Redeem a gift card", "The balance goes down by the order total.")
DOC = "### Document: pricing.pdf\nGift cards never expire."
PREV_TEXT = "\n\n".join([DOC, EPIC, BUY, REDEEM])


# ------------------------------------------------------------------ comparing tickets
def test_a_ticket_added_to_the_epic_is_reported_as_added():
    refund = _ticket("BK-4", "Refund a gift card", "Unused cards are refunded in full.")
    changes = tr.ticket_changes(PREV_TEXT, [("BK-1", EPIC), ("BK-2", BUY), ("BK-3", REDEEM),
                                            ("BK-4", refund)])
    assert changes == {"added": [{"key": "BK-4", "summary": "Refund a gift card"}],
                       "changed": [], "removed": [], "unchanged": 3}
    assert tr.has_changes(changes)


def test_a_new_description_or_summary_is_a_change_and_a_gone_ticket_is_removed():
    buy = _ticket("BK-2", "Buy a gift card", "A card costs 5 to 500.")
    changes = tr.ticket_changes(PREV_TEXT, [("BK-1", EPIC), ("BK-2", buy)])
    assert [c["key"] for c in changes["changed"]] == ["BK-2"]
    assert changes["removed"] == [{"key": "BK-3", "summary": "Redeem a gift card"}]
    renamed = _ticket("BK-3", "Redeem a card", "The balance goes down by the order total.")
    assert tr.ticket_changes(PREV_TEXT, [("BK-1", EPIC), ("BK-2", BUY), ("BK-3", renamed)]
                             )["changed"] == [{"key": "BK-3", "summary": "Redeem a card"}]


def test_status_priority_and_links_moving_is_not_a_change():
    moved = _ticket("BK-2", "Buy a gift card", "A card costs 10 to 500.", status="Done",
                    links="Linked: blocks BK-9 — Checkout")
    changes = tr.ticket_changes(PREV_TEXT, [("BK-1", EPIC), ("BK-2", moved), ("BK-3", REDEEM)])
    assert not tr.has_changes(changes)
    assert changes["unchanged"] == 3


def test_rebuild_keeps_documents_and_replaces_the_tickets():
    refund = _ticket("BK-4", "Refund a gift card", "Unused cards are refunded in full.")
    parts, sources = tr.rebuild(PREV_TEXT, ["pricing.pdf", "jira:BK-1", "jira:BK-2", "jira:BK-3"],
                                [("BK-1", EPIC), ("BK-4", refund)])
    assert parts == [DOC, EPIC, refund]
    assert sources == ["pricing.pdf", "jira:BK-1", "jira:BK-4"]


def test_comments_are_read_again_only_when_the_version_had_them():
    assert not tr.has_comments(PREV_TEXT)
    assert tr.has_comments(PREV_TEXT + "\nComments:\n- Sam: also allow 1000")


# ------------------------------------------------------------------ the endpoint
class _Jira:
    def __init__(self, tickets):
        self.tickets, self.calls = tickets, []

    def ok(self):
        return True

    def collect_tickets(self, keys, comments=False):
        self.calls.append((list(keys), comments))
        return self.tickets


class _Store(_FakeStore):
    def __init__(self, **feature):
        super().__init__()
        self.feature = {"id": "f1", "name": "Gift cards", "project_id": "p1", "version": 2,
                        "group_id": "f0", "key": "BK-1", "match_key": None,
                        "text": PREV_TEXT, "jira_keys": ["BK-1"],
                        "sources": ["pricing.pdf", "jira:BK-1", "jira:BK-2", "jira:BK-3"],
                        "figma": {"fileName": "cards"},
                        "versions": [{"id": "f0", "version": 1}, {"id": "f1", "version": 2}],
                        **feature}
        self.running, self.jobs = [], []

    def get_feature(self, fid):
        return dict(self.feature)

    def feature_running_jobs(self, fid, pid=None):
        return self.running

    def latest_job_for_feature(self, fid, types):
        return {"id": "gen-1"}

    def get_job(self, jid):
        return {"params": {"total": 24, "focus": {"api": 2}}}

    def set_feature_figma(self, fid, figma):
        self.events.append(("figma", figma))


@pytest.fixture
def wired(monkeypatch):
    def wire(store, tickets):
        j = _Jira(tickets)
        launched, children = [], []
        monkeypatch.setattr(feature_routes, "store", store)
        monkeypatch.setattr(feature_routes, "_require_feature_project", lambda req, fid: None)
        monkeypatch.setattr(feature_routes, "_check_jira_keys", lambda pid, keys: None)
        monkeypatch.setattr(feature_routes, "jira_client", lambda: j)
        monkeypatch.setattr(feature_routes.cov, "refresh_ticket_children",
                            lambda s, f, jc: children.append(f["id"]))
        monkeypatch.setattr(feature_routes.state, "embedder", SimpleNamespace(embed=lambda t: [0.0]))
        monkeypatch.setattr(feature_routes, "_generate_feature_summary", lambda *a: "summary")
        monkeypatch.setattr(feature_routes, "current_llm", lambda: None)
        monkeypatch.setattr(feature_routes.cov, "diff_versions",
                            lambda *a, **k: {"keep": ["c1"], "retire": []})
        monkeypatch.setattr(feature_routes, "launch_job",
                            lambda *a, **k: launched.append((a, k)) or "job-9")
        return j, launched, children
    return wire


def _refresh(dry_run):
    return feature_routes.refresh_tickets("f1", request=None,
                                          body=feature_routes.RefreshTicketsIn(dry_run=dry_run))


REFUND = _ticket("BK-4", "Refund a gift card", "Unused cards are refunded in full.")
NOW = [("BK-1", EPIC), ("BK-2", BUY), ("BK-3", REDEEM), ("BK-4", REFUND)]


def test_a_dry_run_reports_the_new_ticket_and_makes_nothing(wired):
    store = _Store()
    j, launched, children = wired(store, NOW)
    out = _refresh(dry_run=True)
    assert out["changed"] and out["changes"]["added"][0]["key"] == "BK-4"
    assert j.calls == [(["BK-1"], False)]
    assert children == ["f1"]                       # PRs naming BK-4 link from now on
    assert not store.created and not launched


def test_refresh_makes_the_next_version_with_the_new_ticket_and_the_old_settings(wired):
    store = _Store()
    _, launched, _ = wired(store, NOW)
    out = _refresh(dry_run=False)
    assert out["feature_id"] == "new-feature" and out["version"] == 3 and out["job_id"] == "job-9"
    args, kwargs = store.created[-1]
    assert args[2] == ["pricing.pdf", "jira:BK-1", "jira:BK-2", "jira:BK-3", "jira:BK-4"]
    assert DOC in args[3] and REFUND in args[3]
    assert kwargs["group_id"] == "f0" and kwargs["jira_keys"] == ["BK-1"]
    assert ("figma", {"fileName": "cards"}) in store.events
    (kind, params), _ = launched[-1]
    assert kind == "generate"
    assert params["total"] == 24 and params["focus"] == {"api": 2}
    assert params["after_ticket_refresh"] is True


def test_nothing_new_in_jira_makes_no_version(wired):
    store = _Store()
    _, launched, _ = wired(store, [("BK-1", EPIC), ("BK-2", BUY), ("BK-3", REDEEM)])
    out = _refresh(dry_run=False)
    assert out["changed"] is False and "job_id" not in out
    assert not store.created and not launched


def test_only_the_latest_version_of_a_jira_feature_can_be_refreshed(wired):
    wired(_Store(versions=[{"id": "f1", "version": 2}, {"id": "f2", "version": 3}]), NOW)
    with pytest.raises(feature_routes.HTTPException) as e:
        _refresh(dry_run=True)
    assert e.value.status_code == 409 and "v3" in e.value.detail
    wired(_Store(jira_keys=[]), NOW)
    with pytest.raises(feature_routes.HTTPException) as e:
        _refresh(dry_run=True)
    assert e.value.status_code == 400


def test_refresh_waits_for_a_running_generation(wired):
    store = _Store()
    store.running = [{"id": "gen-7", "type": "generate"}]
    wired(store, NOW)
    with pytest.raises(feature_routes.HTTPException) as e:
        _refresh(dry_run=False)
    assert e.value.status_code == 409 and not store.created


def test_comments_are_read_when_the_version_was_read_with_them(wired):
    store = _Store(text=PREV_TEXT + "\nComments:\n- Sam: also allow 1000")
    j, _, _ = wired(store, NOW)
    _refresh(dry_run=True)
    assert j.calls == [(["BK-1"], True)]


# ------------------------------------------------------------------ after generation
def test_after_a_refresh_the_ticket_branch_check_starts_once(monkeypatch):
    launched = []
    running = []
    fake = SimpleNamespace(
        get_feature=lambda fid: {"id": fid, "project_id": "p1", "key": "BK-1", "jira_keys": ["BK-1"]},
        feature_running_jobs=lambda fid, pid=None: running)
    monkeypatch.setattr(generation, "store", fake)
    monkeypatch.setattr(generation, "_implementation_repo_docs", lambda pid: [{"_id": "r1"}])
    monkeypatch.setattr(generation, "launch_job", lambda kind, params, **k: launched.append(kind) or "tb-1")
    assert generation._check_ticket_work("f1") == "tb-1"
    assert launched == ["ticket_branches"]
    running.append({"type": "ticket_branches"})
    assert generation._check_ticket_work("f1") is None
    monkeypatch.setattr(generation, "_implementation_repo_docs", lambda pid: [])
    running.clear()
    assert generation._check_ticket_work("f1") is None
    assert launched == ["ticket_branches"]
