"""Scoped API tokens: a scope unlocks specific admin-only operations, nothing else,
and a token can never hand out more than it has."""
import pytest
from fastapi.testclient import TestClient

import auth
import main
from core.token_scopes import TOKEN_SCOPES, WRITE_SCOPES, clean_scopes, scope_allows

client = TestClient(main.app)
AUDIT = []


@pytest.fixture(autouse=True)
def _audit(monkeypatch):
    AUDIT.clear()
    monkeypatch.setattr(main.store, "add_audit", lambda *a, **kw: AUDIT.append((a, kw)) or True)


def _serve(monkeypatch, scopes, role="editor", **extra):
    doc = {"id": "t1", "name": "integration", "role": role, "all_projects": True,
           "project_ids": [], "scopes": scopes, "active": True, "created_at": 0,
           "created_by": None, "last_used_at": None, "expires_at": None, "revoked_at": None}
    doc.update(extra)
    h = auth.hash_token("wq_scoped")
    monkeypatch.setattr(main.store, "get_api_token_by_hash", lambda x: doc if x == h else None)
    monkeypatch.setattr(main.store, "touch_api_token_last_used", lambda tid: None)
    monkeypatch.setattr(main.store, "record_api_token_failure", lambda k, w: 1)
    monkeypatch.setattr(main.store, "api_token_failure_count", lambda k, w: 0)
    monkeypatch.setattr(main.store, "get_api_token", lambda tid: doc if tid == "t1" else None)
    monkeypatch.setattr(main.store, "api_token_creators_active", lambda tok: True)
    monkeypatch.setattr(main.store, "api_token_descendants", lambda tid: [])
    return doc


H = {"Authorization": "Bearer wq_scoped"}


def test_an_editor_token_without_scopes_is_refused_admin_routes(monkeypatch):
    _serve(monkeypatch, [])
    assert client.get("/api/settings", headers=H).status_code == 403
    assert client.post("/api/api-tokens", headers=H, json={"name": "x"}).status_code == 403


def test_settings_read_scope_opens_reading_settings_only(monkeypatch):
    _serve(monkeypatch, ["settings:read"])
    monkeypatch.setattr(main.store, "get_settings", lambda: {})
    assert client.get("/api/settings", headers=H).status_code == 200
    assert client.put("/api/settings", headers=H, json={}).status_code == 403
    assert client.get("/api/users", headers=H).status_code == 403


def test_a_scope_never_opens_users_or_database_routes():
    principal = {"is_service_account": True, "scopes": sorted(TOKEN_SCOPES)}
    for method, path in [("GET", "/api/users"), ("POST", "/api/users"),
                         ("POST", "/api/db-config"), ("POST", "/api/db-migrate"),
                         ("PATCH", "/api/users/u1")]:
        assert scope_allows(principal, method, path) is None, (method, path)


def test_a_person_never_gets_scopes_even_if_the_field_is_present():
    assert scope_allows({"scopes": ["settings:write"]}, "PUT", "/api/settings") is None


def test_scope_routes_match_exactly():
    p = {"is_service_account": True, "scopes": ["repos:write"]}
    assert scope_allows(p, "POST", "/api/projects/p1/repos") == "repos:write"
    assert scope_allows(p, "POST", "/api/projects/p1/github/pat") == "repos:write"
    assert scope_allows(p, "DELETE", "/api/projects/p1") is None
    p = {"is_service_account": True, "scopes": ["analysis:run"]}
    assert scope_allows(p, "POST", "/api/code-analysis") == "analysis:run"
    assert scope_allows(p, "POST", "/api/code-analysis/extra") is None


def test_unknown_scopes_are_rejected():
    assert clean_scopes(["tokens:write", "settings:read", "tokens:write"]) == ["settings:read", "tokens:write"]
    with pytest.raises(ValueError):
        clean_scopes(["root"])
    assert "settings:read" not in WRITE_SCOPES and "settings:write" in WRITE_SCOPES


def _capture_create(monkeypatch):
    made = {}

    def create(name, token_hash, **kw):
        made.update(name=name, **kw)
        return {"id": "t2", "name": name, **kw}
    monkeypatch.setattr(main.store, "create_api_token", create)
    monkeypatch.setattr(main.store, "get_project", lambda pid: {"id": pid})
    return made


def test_a_token_with_tokens_write_can_create_a_narrower_token_and_it_is_audited(monkeypatch):
    _serve(monkeypatch, ["tokens:write", "repos:write"])
    made = _capture_create(monkeypatch)
    r = client.post("/api/api-tokens", headers=H,
                    json={"name": "repo bot", "role": "editor", "scopes": ["repos:write"]})
    assert r.status_code == 200, r.text
    assert made["scopes"] == ["repos:write"] and made["created_by"] == "token:t1"
    assert made["expires_at"] is not None          # change scopes must expire (90 days)
    assert any("api_token.scope_used" in str(a) for a in AUDIT)


@pytest.mark.parametrize("body,msg", [
    ({"name": "x", "scopes": ["settings:write"]}, "scopes it doesn't have"),
    ({"name": "x", "role": "editor"}, "higher role"),
])
def test_a_token_cannot_hand_out_more_than_it_has(monkeypatch, body, msg):
    _serve(monkeypatch, ["tokens:write"], role="viewer" if "role" in body else "editor")
    _capture_create(monkeypatch)
    r = client.post("/api/api-tokens", headers=H, json=body)
    assert r.status_code == 403 and msg in r.text


def test_a_project_limited_token_cannot_grant_all_projects(monkeypatch):
    _serve(monkeypatch, ["tokens:write"], all_projects=False, project_ids=["p1"])
    _capture_create(monkeypatch)
    r = client.post("/api/api-tokens", headers=H, json={"name": "x", "all_projects": True})
    assert r.status_code == 403


def test_change_scopes_cannot_outlive_a_year(monkeypatch):
    monkeypatch.setattr(main.store, "create_api_token", lambda *a, **k: {})
    _serve(monkeypatch, ["tokens:write", "settings:write"])
    r = client.post("/api/api-tokens", headers=H,
                    json={"name": "x", "scopes": ["settings:write"], "expires_in_days": 400})
    assert r.status_code == 400 and "365" in r.text


def test_a_token_only_revokes_itself_or_tokens_it_created(monkeypatch):
    doc = _serve(monkeypatch, ["tokens:write"])
    others = {"t9": {"id": "t9", "name": "someone else's", "created_by": "user1"},
              "t8": {"id": "t8", "name": "mine", "created_by": "token:t1"}}
    monkeypatch.setattr(main.store, "get_api_token", lambda tid: others.get(tid) or (doc if tid == "t1" else None))
    monkeypatch.setattr(main.store, "revoke_api_token", lambda tid: {"id": tid})
    monkeypatch.setattr(main.store, "api_token_descendants",
                        lambda tid: ["t8"] if tid == "t1" else [])
    assert client.delete("/api/api-tokens/t9", headers=H).status_code == 403
    assert client.delete("/api/api-tokens/t8", headers=H).status_code == 200


# ---- a project-limited token stays inside its projects ---------------------------------

def _limited(monkeypatch, scopes):
    """A token limited to project pA."""
    return _serve(monkeypatch, scopes, all_projects=False, project_ids=["pA"])


def _boom(*a, **k):
    raise AssertionError("must not be reached for another project's resource")


def test_analysis_run_cannot_analyse_a_pr_in_another_project(monkeypatch):
    _limited(monkeypatch, ["analysis:run"])
    monkeypatch.setattr(main.store, "get_repo", lambda rid: {"id": rid, "project_id": "pB"})
    monkeypatch.setattr(main.store.repos, "find_one", _boom)
    r = client.post("/api/analyze-pr", headers=H, json={"repo_id": "rB", "number": 7})
    assert r.status_code == 403, r.text


def test_content_delete_cannot_delete_another_projects_cycle_template(monkeypatch):
    _limited(monkeypatch, ["content:delete"])
    monkeypatch.setattr(main.store, "get_cycle_template",
                        lambda tid: {"id": tid, "project_id": "pB"})
    monkeypatch.setattr(main.store, "delete_cycle_template", _boom)
    assert client.delete("/api/cycle-templates/tB", headers=H).status_code == 403


def test_content_delete_still_deletes_its_own_projects_cycle_template(monkeypatch):
    _limited(monkeypatch, ["content:delete"])
    monkeypatch.setattr(main.store, "get_cycle_template",
                        lambda tid: {"id": tid, "project_id": "pA"})
    monkeypatch.setattr(main.store, "delete_cycle_template", lambda tid: {"deleted": tid})
    assert client.delete("/api/cycle-templates/tA", headers=H).status_code == 200


def test_analysis_repo_ids_from_another_project_are_ignored(monkeypatch):
    """/api/code-analysis and /api/analyze check the body's project_id; the repo_ids
    next to it must belong to that project too."""
    from bson import ObjectId

    from core import deps
    ra, rb = str(ObjectId()), str(ObjectId())
    docs = {ra: {"_id": ObjectId(ra), "project_id": "pA", "repo_type": "app"},
            rb: {"_id": ObjectId(rb), "project_id": "pB", "repo_type": "app"}}
    monkeypatch.setattr(deps.store.repos, "find_one", lambda q, *a, **k: docs.get(str(q["_id"])))
    got = deps._implementation_repo_docs("pA", [ra, rb])
    assert [str(d["_id"]) for d in got] == [ra]


def test_instance_wide_scopes_do_nothing_on_a_project_limited_token(monkeypatch):
    _limited(monkeypatch, ["settings:read", "audit:read"])
    monkeypatch.setattr(main.store, "get_settings", lambda: {})
    assert client.get("/api/settings", headers=H).status_code == 403
    assert client.get("/api/audit-logs", headers=H).status_code == 403


def test_instance_wide_scopes_need_an_all_projects_token(monkeypatch):
    _serve(monkeypatch, ["tokens:write", "settings:read"])
    _capture_create(monkeypatch)
    r = client.post("/api/api-tokens", headers=H,
                    json={"name": "x", "all_projects": False, "project_ids": ["pA"],
                          "scopes": ["settings:read"]})
    assert r.status_code == 400 and "all projects" in r.text


# ---- revoking a token also revokes the tokens made from it -----------------------------

def _token_store():
    import mongomock

    from store import Store
    s = Store.__new__(Store)
    s.api_tokens = mongomock.MongoClient().db.api_tokens
    return s


def _add(s, created_by, active=True, expires_at=None):
    return str(s.api_tokens.insert_one({"name": "t", "active": active, "created_by": created_by,
                                        "expires_at": expires_at}).inserted_id)


def test_revoking_a_parent_revokes_its_children_and_grandchildren():
    s = _token_store()
    parent = _add(s, "user1")
    child = _add(s, f"token:{parent}")
    grandchild = _add(s, f"token:{child}")
    other = _add(s, "user1")
    assert set(s.api_token_descendants(parent)) == {child, grandchild}
    s.revoke_api_token(parent)
    active = {str(d["_id"]): d["active"] for d in s.api_tokens.find({})}
    assert active == {parent: False, child: False, grandchild: False, other: True}


def test_a_child_whose_creator_is_revoked_or_expired_is_refused():
    import time
    s = _token_store()
    revoked = _add(s, "user1", active=False)
    expired = _add(s, "user1", expires_at=time.time() - 5)
    live = _add(s, "user1")
    assert s.api_token_creators_active({"created_by": f"token:{revoked}"}) is False
    assert s.api_token_creators_active({"created_by": f"token:{expired}"}) is False
    assert s.api_token_creators_active({"created_by": f"token:{_add(s, f'token:{revoked}')}"}) is False
    assert s.api_token_creators_active({"created_by": f"token:{live}"}) is True
    assert s.api_token_creators_active({"created_by": "user1"}) is True


def test_the_resolver_refuses_a_token_whose_creator_was_revoked(monkeypatch):
    _serve(monkeypatch, ["settings:read"], created_by="token:t0")
    monkeypatch.setattr(main.store, "get_settings", lambda: {})
    monkeypatch.setattr(main.store, "api_token_creators_active", lambda tok: False)
    assert client.get("/api/settings", headers=H).status_code == 401
