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
    assert client.delete("/api/api-tokens/t9", headers=H).status_code == 403
    assert client.delete("/api/api-tokens/t8", headers=H).status_code == 200
