"""System/misc endpoints: health/status (Mongo connectivity, embedding + LLM
health, thresholds), the dashboard summary, the global tag list, RAG
"retrieve" (find existing test cases relevant to a new requirement), and the
GitHub sync-poller status.

Extracted from app/main.py (docs/dev/REFACTOR_PLAN.md section 14, Phase 6, router
19/20). Handler bodies are unchanged aside from the ``@app.`` -> ``@router.``
decorator swap.

These 5 routes + 1 model were three non-contiguous blocks in the original
main.py (status; then dashboard/tags/RetrieveIn/retrieve; then sync_status,
~20 lines later, past the now-extracted develop/webhook routes). ``_trunc``
(only used by ``retrieve``) moves with it. No new shared-helper deviation was
needed: store, BOOT, current_llm/current_poll_interval, and the core.config
constants were already centralized in earlier phases.
"""
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core import state
from core.bootstrap import BOOT
from core.config import CASE_AUTO, GITHUB_TOKEN, GITLAB_BASE_URL, STEP_AUTO, SUGGEST, VERSION
from core.deps import current_llm, current_poll_interval
from core.security import _allowed_project_ids, _case_project_ids, _current_user
from core.state import SYNC, store

router = APIRouter()


@router.get("/api/status")
def status():
    ok = False
    try:
        ok = store.ping()
    except Exception:  # noqa: BLE001
        pass
    return {"app": "wardenIQ", "version": VERSION, "boot": BOOT, "mongo_connected": ok,
            "counts": store.counts() if ok else {},
            "indexes": store.index_status() if ok else {},
            "embedding": {"provider": state.embedder.provider, "model": state.embedder.model,
                          "dims": state.embedder.dim, "health": state.embedder.health()},
            "llm": (lambda lm: {"model": lm.model, "provider": lm.provider, "health": lm.health()})(current_llm()),
            "thresholds": {"step_auto_reuse": STEP_AUTO, "case_auto_reuse": CASE_AUTO,
                           "suggest": SUGGEST}}


@router.get("/api/dashboard")
def dashboard(request: Request):
    allowed = _allowed_project_ids(_current_user(request))
    try:
        payload = store.dashboard(project_ids=allowed)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e))
    # Issue #177: dashboard and repository-list counts are fetched
    # independently while PRs stream in during a sync, so a mid-sync snapshot
    # can disagree with the repo list fetched seconds earlier. Surface the
    # poller's state so the UI can label the counts as in-progress instead
    # of presenting a mid-flight number as final.
    payload["sync"] = {"running": SYNC["running"], "ingested": SYNC["ingested"]}
    return payload


@router.get("/api/tags")
def tags(request: Request):
    return {"tags": store.all_tags(project_ids=_allowed_project_ids(_current_user(request)))}


class RetrieveIn(BaseModel):
    text: str
    type: str | None = None
    limit: int = 8


@router.post("/api/retrieve")
def retrieve(req: RetrieveIn, request: Request):
    """RAG: find existing test cases relevant to a new requirement (for reuse)."""
    limit = max(1, min(int(req.limit or 8), 50))
    allowed = _allowed_project_ids(_current_user(request))
    emb = state.embedder.embed(req.text, task="query")
    # Scoped users only see cases linked to their projects: over-fetch, then filter.
    results, pipeline = store.search_cases(emb, limit=limit if allowed is None else limit * 5,
                                           ctype=req.type)
    if allowed is not None:
        def _visible(r):
            try:
                pids, _ = _case_project_ids(r.get("id"))
            except HTTPException:
                return False
            return bool(pids & allowed)
        results = [r for r in results if _visible(r)][:limit]
    return {"query": req.text, "results": results, "pipeline": _trunc(pipeline)}


@router.get("/api/sync/status")
def sync_status():
    return {**SYNC, "poll_interval_s": current_poll_interval(),
            "github_authenticated": bool(GITHUB_TOKEN),
            "gitlab_host": urlsplit(GITLAB_BASE_URL).hostname}


def _trunc(pipeline):
    import copy
    p = copy.deepcopy(pipeline)
    for st in p:
        vs = st.get("$vectorSearch")
        if vs and isinstance(vs.get("queryVector"), list):
            full = vs["queryVector"]
            vs["queryVector"] = [round(v, 4) for v in full[:6]] + [f"...({len(full)} dims)"]
    return p
