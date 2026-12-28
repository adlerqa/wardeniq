
import os
import re
import time

import coverage as cov

from core import state
from core.config import ENV_FILE_PATH
from core.deps import (
    _gather_external, _generate_feature_summary, _implementation_repo_docs, _oid,
    _write_env_var, chunks_for_index, current_embedder, current_llm, gh_client,
)
from core.logging_setup import get_logger
from core.state import store  # noqa: F401  (bare name-import is safe: store is
                               # mutated, never rebound)
from testgen.service import generate_fresh_testcases_pipeline, stage_durations

from workers.registry import JOB_WORKERS, launch_job
from workers.repo_scan_worker import _apply_import_overlays, _rescan_pool_for_feature

log = get_logger("generation")


def _gen_worker(jid, params):
    # Declared outside the try so a mid-pipeline exception still leaves whatever
    # stages DID complete available below (issue #48 — capture timing data even
    # when a stage fails, "where practical").
    _timing_sink: list = []
    try:
        def update_fn(stage, progress=None):
            store.update_job_progress(jid, stage, progress)

        res = generate_fresh_testcases_pipeline(
            store=store,
            llm=current_llm(),
            embedder=state.embedder,
            params=params,
            update_job_fn=update_fn,
            timing_sink=_timing_sink,
        )
        store.merge_job_result(jid, **res)

        # Auto-trigger automation coverage for any connected test repos so the
        # Gap Analysis pane is fresh as soon as the user opens it. Scoped to
        # this single feature to keep LLM cost bounded.
        try:
            fid = params.get("feature_id")
            feature = store.get_feature(fid) if fid else None
            if feature and feature.get("project_id"):
                # Coverage trend history (issue #45): a completed generation run
                # is one of the events worth a point-in-time snapshot.
                try:
                    store.save_coverage_snapshot(feature["project_id"], "generation",
                                                 job_id=jid)
                except Exception as snap_e:  # noqa: BLE001
                    log.warning("[coverage-snapshot] skipped: %s", snap_e)
                test_repos = store.repos_for_project(
                    feature["project_id"], repo_type="test")
                for tr in test_repos:
                    if tr.get("scan_status") == "running":
                        continue
                    launch_job("test_repo_scan", {
                        "repo_id": tr["id"], "feature_id": fid},
                        label=f"Auto-scan · {tr.get('full_name')}",
                        project_id=feature["project_id"], feature_id=fid)
        except Exception as auto_e:  # noqa: BLE001
            log.warning("[auto-scan] skipped: %s", auto_e)
        # An epic's child tickets link their PRs, branches and commits to this feature:
        # read them now so PRs that arrive from here on are linked as they come in.
        try:
            import coverage as cov
            from core.deps import jira_client
            fid3 = params.get("feature_id")
            feat3 = store.get_feature(fid3) if fid3 else None
            if feat3 and cov.feature_ticket_keys(feat3):
                cov.refresh_ticket_children(store, feat3, jira_client())
        except Exception as ch_e:  # noqa: BLE001
            log.warning("[ticket-children] skipped: %s", ch_e)
        # Refresh tickets: the new version's cases are ready, so judge the tickets' branches
        # and PRs against them (a new ticket's work included).
        if params.get("after_ticket_refresh"):
            try:
                _check_ticket_work(params.get("feature_id"))
            except Exception as tb_e:  # noqa: BLE001
                log.warning("[ticket-refresh] ticket branch check skipped: %s", tb_e)
        # Once the project's code has been indexed (Mind Map → "Index code"), every new
        # feature is reviewed against that saved index straight away, on a bounded budget:
        # the code is ranked by relevance to this feature and only the top windows are
        # read by the model. MINDMAP_AUTO_REVIEW=false turns this off.
        try:
            _auto_review_new_feature(params.get("feature_id"))
        except Exception as ar_e:  # noqa: BLE001
            log.warning("[auto-review] skipped: %s", ar_e)
        # GAP4: a freshly (re)generated feature may now match rows sitting in the
        # imported pool — rescan and promote the evidence-backed ones.
        try:
            fid2 = params.get("feature_id")
            feat2 = store.get_feature(fid2) if fid2 else None
            if feat2:
                _rescan_pool_for_feature(feat2)     # GAP4
                _apply_import_overlays(feat2)         # GAP3
        except Exception as re_e:  # noqa: BLE001
            log.warning("[import-recheck] skipped: %s", re_e)
    except Exception as e:
        if len(_timing_sink) > 1:   # more than just the "_start" sentinel
            store.merge_job_result(jid, stage_timings=stage_durations(_timing_sink))
        store.update_job(jid, status="failed", stage="error", error=str(e))
        raise e


def _check_ticket_work(fid):
    """Start the ticket branch and PR check for a feature, as the Ticket branches button does,
    unless the feature has no ticket, the project has no implementation repo or a check is
    already running. Returns the job id or None."""
    feature = store.get_feature(fid) if fid else None
    if not feature:
        return None
    keys = cov.feature_ticket_keys(feature)
    if not keys or not _implementation_repo_docs(feature["project_id"]):
        return None
    if any(j.get("type") == "ticket_branches"
           for j in store.feature_running_jobs(fid, feature["project_id"])):
        return None
    return launch_job("ticket_branches", {"feature_id": fid, "only_failed": False, "force": False},
                      label=f"Ticket branches — {', '.join(keys)}",
                      project_id=feature["project_id"], feature_id=fid)


AUTO_REVIEW = os.getenv("MINDMAP_AUTO_REVIEW", "true").lower() != "false"
AUTO_REVIEW_MAX_WINDOWS = int(os.getenv("MINDMAP_AUTO_MAX_WINDOWS", "8"))


def _auto_review_new_feature(fid):
    """Start a Mind Map review of one new feature against the project's code index, if the
    code has been indexed. Returns the job id, or None when nothing was started.

    Cost policy: this calls the model on behalf of whoever generated the feature (an editor
    can), unlike the other analyses, which are admin-only. It runs only after an admin has
    indexed the project's code (Index code is admin-only), and each review is capped at
    MINDMAP_AUTO_MAX_WINDOWS windows (8 by default). MINDMAP_AUTO_REVIEW=false turns it off."""
    if not AUTO_REVIEW or not fid:
        return None
    from core.deps import _implementation_repo_docs
    f = store.get_feature(fid)
    if not f or not f.get("project_id") or not store.feature_test_case_ids(fid):
        return None
    repos = _implementation_repo_docs(f["project_id"])
    if not any(store.get_code_index(str(r["_id"])) for r in repos):
        return None        # never indexed: nothing saved to review against yet
    if any(j.get("type") == "codeanalysis" and j.get("this_feature")
           for j in store.feature_running_jobs(fid, f["project_id"])):
        return None        # a review of this feature is already running
    return launch_job("codeanalysis", {
        "project_id": f["project_id"], "repo_ids": [], "branches": {}, "branch": "",
        "force_reindex": False, "feature_ids": [fid], "index_only": False,
        "max_windows": AUTO_REVIEW_MAX_WINDOWS},
        label=f"Mind Map — new feature · {f.get('name') or fid}",
        project_id=f["project_id"], feature_id=fid)


JOB_WORKERS["generate"] = _gen_worker


def _ingest_worker(jid, params):
    """Background ingestion for external sources; augments the feature's corpus with
    progress updates, then chains generation on the same job."""
    fid = params["feature_id"]
    pid = params["project_id"]
    name = params.get("name") or ""
    parts = list(params.get("base_parts") or [])
    sources = list(params.get("base_sources") or [])

    figma_data, warnings = _gather_external(
        parts, sources,
        figma_urls=params.get("figma_urls") or [], pdf_figma=params.get("pdf_figma") or [],
        confluence_urls=params.get("confluence_urls") or [],
        confluence_children=params.get("confluence_children", True),
        crawl_seeds=params.get("crawl_seeds") or [],
        jira_keys=params.get("jira_keys") or [], jira_comments=params.get("jira_comments", False),
        jid=jid)
    if figma_data:
        store.set_feature_figma(fid, figma_data)

    # ---- Rebuild corpus, update the feature, re-index for RAG ----
    store.update_job_progress(jid, "Indexing evidence", 40)
    raw = "\n\n".join(parts)
    if not raw.strip():
        store.update_job(jid, status="failed", stage="error",
                         error="No readable content from the provided sources. " + "; ".join(warnings[:3]))
        return
    if params.get("jira_keys") and len(raw) < 200:
        store.update_job(jid, status="failed", stage="error",
                         error=f"The Jira tickets ({', '.join(params['jira_keys'])}) have almost no text. "
                               "Add descriptions or acceptance criteria, or attach a document too.")
        return
    summary = _generate_feature_summary(name, raw)
    emb = state.embedder.embed(raw[:2000])
    store.update_feature_doc(fid, sources, raw, summary, emb)
    chunks = chunks_for_index(parts, sources)
    store.add_feature_chunks(fid, pid, chunks)
    if warnings:
        store.update_job_progress(jid, "Some sources skipped — " + "; ".join(warnings[:3]), 45)

    # ---- Generate on the SAME job (reuses the generate worker + auto test-repo scan) ----
    _gen_worker(jid, {"feature_id": fid, "text": raw,
                      "focus": params.get("focus"), "total": params.get("total")})


JOB_WORKERS["ingest"] = _ingest_worker


def _reembed_worker(jid, params):
    """Switch the embedding model: rebuild all vector indexes at the new dimension
    and re-embed every stored vector. Search/dedup/Mind-Map are degraded until this
    finishes (the vectors and indexes are being replaced)."""
    # CRITICAL (docs/dev/REFACTOR_PLAN.md 2.6): rebind via the qualified `state.embedder`
    # attribute, never `global embedder` — this is the app's one live-reassignment
    # of the embedder singleton, and every other consumer reads `state.embedder`
    # (not a name-imported local), so they must all observe this exact rebind.
    state.embedder = current_embedder()    # now points at the newly-saved model
    dim = int(params.get("dim") or state.embedder.dim)
    store.update_job_progress(jid, "Dropping old vector indexes", 3)
    store.drop_vector_indexes()
    counts = store.reembed_all(lambda t: state.embedder.embed(t),
                               progress=lambda s, p: store.update_job_progress(jid, s, p))
    store.update_job_progress(jid, "Building vector indexes at new dimension", 96)
    store.create_vector_indexes(dim)
    store.merge_job_result(jid, reembedded=counts, dim=dim,
                           provider=state.embedder.provider, model=state.embedder.model)
    store.update_job_progress(jid, "done", 100)


JOB_WORKERS["reembed"] = _reembed_worker


def _migrate_worker(jid, params):
    """Copy the whole database to a target MongoDB, VERIFY the copy, then point MONGO_URI
    at it (.env). The app keeps running on the CURRENT database until the user restarts,
    so a failed or partial copy never strands them -- the source stays authoritative.

    Fails closed (#111): if the copy cannot be verified, or verification finds a
    mismatch, the job FAILS with the details in its error, `.env` is NOT written, and
    the result records `switched: False` -- the user is never shown an ordinary success
    for a target that might be incomplete. A failed job also ends the "migration in
    progress" state, so new work is accepted again.

    KNOWN GAP (#111, documented rather than fixed here -- it needs its own sizing):
    progress (update_job_progress) is written only to the SOURCE database's `jobs`
    collection. If the app process restarts mid-migration that record is not visible
    from the target and the copy is not resumable. The idle check in
    api/routes/settings.py's db_migrate() makes this rare (nothing else should be
    running), but an operator-initiated restart mid-copy still hits it.
    Migration is a best-effort snapshot taken while the system is idle, not a
    transactionally consistent point-in-time backup."""
    target = params["target_uri"]
    overwrite = bool(params.get("overwrite"))
    override_busy = bool(params.get("override_busy"))
    store.update_job_progress(jid, "Starting migration", 2)
    counts = store.migrate_to(
        target, overwrite=overwrite,
        progress=lambda s, p: store.update_job_progress(jid, s, p))

    store.update_job_progress(jid, "Verifying the copied data", 92)
    try:
        verification = store.verify_migration(target, counts, allow_source_drift=override_busy)
    except Exception as e:  # noqa: BLE001
        log.error("[migrate] job=%s verification could not run: %r", jid, e)
        store.merge_job_result(jid, copied=counts, verified=False, switched=False,
                               restart_required=False)
        raise RuntimeError(
            "The data was copied, but the copy could not be verified "
            f"({type(e).__name__}: {str(e)[:150]}). wardenIQ was NOT switched to the new "
            "database. Check the target is reachable, then run the switch again "
            "(choose to replace the data already copied).") from e
    store.merge_job_result(jid, copied=counts, total_docs=sum(counts.values()),
                           verification=verification, verified=verification["ok"],
                           warnings=verification["warnings"])
    if not verification["ok"]:
        log.error("[migrate] job=%s verification FAILED: %s", jid, verification["failures"])
        store.merge_job_result(jid, switched=False, restart_required=False)
        raise RuntimeError(
            "The copy did not pass verification, so wardenIQ was NOT switched to the new "
            "database: " + "; ".join(verification["failures"]) + ". Your current database "
            "is unchanged. Run the switch again (choose to replace the data already "
            "copied) once nothing else is running.")
    if verification["warnings"]:
        log.warning("[migrate] job=%s best-effort snapshot (override): %s", jid,
                    verification["warnings"])

    store.update_job_progress(jid, "Pointing wardenIQ at the new database (.env)", 97)
    ok, err = _write_env_var(ENV_FILE_PATH, "MONGO_URI", target)
    if not ok:
        raise RuntimeError(f"data was copied, but writing the config file failed: {err}")
    store.merge_job_result(
        jid, switched=True, restart_required=True, apply_cmd="docker compose up -d",
        # Index rebuilding on the target happens via ensure_indexes() on the next boot,
        # which only happens once the user restarts -- this is how to confirm it worked.
        post_restart_check="After restarting, sign in as an admin and open /api/db-status: "
                           "boot.ready should be true and every entry under indexes "
                           "should be true (search indexes are queryable). Details: "
                           "docs/configuration.md, \"Switching databases\".")
    store.update_job_progress(jid, "done", 100)


JOB_WORKERS["migrate"] = _migrate_worker


def _develop_worker(jid, params):
    feature = store.get_feature(params["feature_id"])
    cases = store.get_feature_cases(params["feature_id"])
    if not feature or not cases:
        raise RuntimeError("feature has no test cases")
    repo = store.repos.find_one({"_id": _oid(params["repo_id"])})
    if not repo:
        raise RuntimeError("repo not found")
    owner, name = repo["owner"], repo["name"]
    base_branch, language = params["base_branch"], params["language"]
    fname = feature.get("name", "feature")
    store.update_job(jid, stage="generating implementation code")
    gen = cov.generate_feature_code(current_llm(), language, fname, feature.get("text", ""), cases)
    if gen.get("error") or not gen.get("files"):
        raise RuntimeError(gen.get("error", "no code generated"))
    files = gen["files"]
    store.merge_job_result(jid, files=[f["path"] for f in files], notes=gen.get("notes", ""))
    slug = re.sub(r"[^a-z0-9]+", "-", fname.lower()).strip("-")[:40] or "feature"
    branch = f"wardeniq/{slug}-v{feature.get('version', 1)}"
    store.update_job(jid, stage=f"creating branch {branch}")
    base_sha = gh_client().branch_sha(owner, name, base_branch)
    try:
        gh_client().create_branch(owner, name, branch, base_sha)
    except Exception:  # branch exists → unique suffix
        branch = f"{branch}-{int(time.time())}"
        gh_client().create_branch(owner, name, branch, base_sha)
    for i, f in enumerate(files):
        store.update_job(jid, stage=f"committing {i+1}/{len(files)}: {f['path']}")
        gh_client().put_file(owner, name, f["path"], f["content"],
                             f"wardenIQ: implement {fname} ({f['path']})", branch)
    store.update_job(jid, stage="opening pull request")
    body = (f"Implementation generated by **wardenIQ** for feature **{fname}** "
            f"(v{feature.get('version', 1)}).\n\n{gen.get('notes','')}\n\n"
            f"Built to satisfy {len(cases)} acceptance test cases:\n"
            + "\n".join(f"- {c['title']}" for c in cases[:40]))
    pr = gh_client().create_pull(owner, name, f"wardenIQ: implement {fname}",
                                 branch, base_branch, body)
    store.merge_job_result(jid, pr_number=pr.get("number"), pr_url=pr.get("html_url"),
                           branch=branch, repo_id=str(repo["_id"]), cases=len(cases),
                           file_count=len(files))


JOB_WORKERS["develop"] = _develop_worker
