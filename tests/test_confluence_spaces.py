"""Listing Confluence spaces for the project picker (no network: httpx.get is faked)."""
import httpx
import pytest
from fastapi import HTTPException

import jira
from api.routes import jira_atlassian as routes


def _resp(data, status=200):
    return httpx.Response(status, json=data, request=httpx.Request("GET", "https://x.atlassian.net"))


def _space(key, kind="global"):
    return {"key": key, "name": f"Space {key}", "type": kind}


@pytest.fixture
def client():
    return jira.Jira("https://x.atlassian.net", "me@x.com", "tok")


def test_every_page_and_type_is_listed_with_personal_spaces_last(client, monkeypatch):
    calls = []
    pages = {
        None: {"results": [_space("~me", "personal"), _space("ENG")],
               "_links": {"next": "https://elsewhere.example/wiki/api/v2/spaces?limit=250&cursor=a%3D%3D"}},
        "a==": {"results": [_space("DOCS", "collaboration")], "_links": {}},
    }

    def fake_get(url, params=None, **kw):
        calls.append((url, params))
        return _resp(pages[params.get("cursor")])

    monkeypatch.setattr(httpx, "get", fake_get)
    assert [s["key"] for s in client.list_confluence_spaces()] == ["ENG", "DOCS", "~me"]
    assert [url for url, _ in calls] == ["https://x.atlassian.net/wiki/api/v2/spaces"] * 2
    assert all("type" not in params for _, params in calls)


@pytest.mark.parametrize("status, code, text", [(401, 400, "authentication failed"),
                                                (403, 403, "access denied"),
                                                (404, 404, "not found")])
def test_a_confluence_failure_is_reported_not_shown_as_no_spaces(client, monkeypatch, status, code, text):
    def fake_get(url, **kw):
        return _resp({}, status) if "/wiki/" in url else _resp({"displayName": "Me"})

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr(routes, "jira_client", lambda: client)
    with pytest.raises(HTTPException) as e:
        routes.list_accessible_confluence_spaces()
    assert e.value.status_code == code
    assert text in e.value.detail


def test_an_account_with_no_visible_spaces_gets_an_empty_list(client, monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda url, **kw: _resp({"results": [], "_links": {}}))
    monkeypatch.setattr(routes, "jira_client", lambda: client)
    assert routes.list_accessible_confluence_spaces() == {"spaces": []}
