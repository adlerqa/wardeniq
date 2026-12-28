"""API token management routes (issue #37): admin-only CRUD for the bearer
tokens resolved by core/token_auth.py. Mirrors api/routes/users.py's shape
(project-access validation, audit logging) for a principal that is a service
account rather than a person.

/api/api-tokens is added to core/security.py's ADMIN_PATHS, so the gateway
already enforces admin-only here — no per-route role check needed, same as
/api/users.
"""
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import auth
from core.audit import _audit
from core.security import _current_user
from core.state import store
from core.token_scopes import (DEFAULT_SCOPED_TOKEN_DAYS, INSTANCE_SCOPES, MAX_SCOPED_TOKEN_DAYS,
                               WRITE_SCOPES, clean_scopes, scope_catalog)

router = APIRouter()

# Service-account tokens are scoped to viewer/editor only (issue #37 scope: "a
# principal ... with a role (viewer / editor)") — no admin bearer tokens.
_TOKEN_ROLES = ("viewer", "editor")


_ROLE_RANK = {"viewer": 0, "editor": 1}


@router.get("/api/api-tokens")
def list_api_tokens(request: Request):
    me = _current_user(request)
    tokens = store.list_api_tokens()
    if me and me.get("is_service_account"):
        # A token managing tokens sees only itself and the tokens it created.
        mine = f"token:{me.get('token_id')}"
        tokens = [t for t in tokens if t["id"] == me.get("token_id") or t.get("created_by") == mine]
    return {"tokens": tokens, "scopes": scope_catalog()}


class ApiTokenIn(BaseModel):
    name: str
    role: str = "viewer"
    all_projects: bool = True
    project_ids: list[str] = []
    expires_in_days: int | None = None
    # Admin-only operations this token may also do; see GET /api/api-tokens "scopes".
    scopes: list[str] = []


@router.post("/api/api-tokens")
def create_api_token(body: ApiTokenIn, request: Request):
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "a name is required")
    role = body.role if body.role in _TOKEN_ROLES else "viewer"
    all_projects = bool(body.all_projects)
    project_ids = [] if all_projects else [p for p in (body.project_ids or []) if store.get_project(p)]
    if not all_projects and not project_ids:
        raise HTTPException(400, "select at least one project, or grant access to all projects")
    try:
        scopes = clean_scopes(body.scopes)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    instance = sorted(set(scopes) & INSTANCE_SCOPES)
    if instance and not all_projects:
        raise HTTPException(400, f"{', '.join(instance)} cover every project, so they need a "
                                 "token with access to all projects")
    days = body.expires_in_days
    if days is not None and days <= 0:
        raise HTTPException(400, "expires_in_days must be positive")
    if set(scopes) & WRITE_SCOPES:
        # A token that can change configuration, repos or other tokens must expire.
        if days is None:
            days = DEFAULT_SCOPED_TOKEN_DAYS
        if days > MAX_SCOPED_TOKEN_DAYS:
            raise HTTPException(400, f"a token with change scopes can last at most "
                                     f"{MAX_SCOPED_TOKEN_DAYS} days")
    expires_at = time.time() + days * 86400 if days is not None else None
    me = _current_user(request)
    if me and me.get("is_service_account"):
        # A token can't hand out more than it has: same or lower role, a subset of its
        # scopes and projects, and an expiry no later than its own.
        if _ROLE_RANK.get(role, 0) > _ROLE_RANK.get(me.get("role"), 0):
            raise HTTPException(403, "a token can't create a token with a higher role than its own")
        extra = set(scopes) - set(me.get("scopes") or [])
        if extra:
            raise HTTPException(403, f"a token can't grant scopes it doesn't have: {', '.join(sorted(extra))}")
        if not me.get("all_projects", True):
            mine = set(me.get("project_ids") or [])
            if all_projects or not set(project_ids) <= mine:
                raise HTTPException(403, "a token can't grant projects it doesn't have")
        own = store.get_api_token(me.get("token_id")) or {}
        if own.get("expires_at") and (expires_at is None or expires_at > own["expires_at"]):
            expires_at = own["expires_at"]
    plaintext = "wq_" + auth.gen_invite_token()
    token = store.create_api_token(
        name, auth.hash_token(plaintext), role=role, all_projects=all_projects,
        project_ids=project_ids, created_by=(me.get("id") if me else None),
        expires_at=expires_at, scopes=scopes)
    _audit(request, "api_token.created", target=name,
           new={"role": role, "all_projects": all_projects, "project_ids": project_ids,
                "scopes": scopes, "expires_at": expires_at})
    # The plaintext is returned exactly once, here — never stored, never logged,
    # never returned again by any other endpoint (list/get only ever return the hash-
    # backed _token_out shape, which has no plaintext field).
    return {"token": token, "plaintext": plaintext}


@router.delete("/api/api-tokens/{tid}")
def revoke_api_token(tid: str, request: Request):
    existing = store.get_api_token(tid)
    if not existing:
        raise HTTPException(404, "token not found")
    me = _current_user(request)
    if me and me.get("is_service_account") and tid != me.get("token_id") \
            and tid not in store.api_token_descendants(me.get("token_id")):
        raise HTTPException(403, "a token can only revoke itself or tokens made from it")
    also = store.api_token_descendants(tid)
    store.revoke_api_token(tid)
    _audit(request, "api_token.revoked", target=existing.get("name"),
           new={"also_revoked": also} if also else None)
    return {"revoked": tid, "also_revoked": also}
