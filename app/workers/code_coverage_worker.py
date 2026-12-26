"""PR/MR code-coverage ingestion + the "code_coverage" manual-run job.

Moved out of main.py (Phase 3 of docs/dev/REFACTOR_PLAN.md). This groups `ingest_pr`
(the shared PR-ingestion pipeline: register the PR, map it to a feature,
fetch changed files, run grounded+LLM coverage) and its helpers together with
the "code_coverage" job worker, since the worker is just a thin manual-trigger
wrapper around `ingest_pr`.

`ingest_pr` / `_fetch_pr_and_files` / `ingest_pr_tracked` / `_pr_coverage` are
also called from code that stays in main.py for now (the GitHub/GitLab
webhook route handlers, and `sync_repo` — the polling loop, a Phase 4
background/poller.py concern) — main.py re-imports them back from this
module (see the `from workers.code_coverage_worker import (...)` block there)
rather than duplicating them, exactly the same cross-import pattern already
used for workers/repo_scan_worker.py's helpers.

`jira_client` was moved to core/deps.py in this same phase (a documented
deviation, alongside `_oid`) specifically so `ingest_pr` could depend on it
without main.py needing to be imported back into this module — that would
create a main.py <-> workers.code_coverage_worker circular import.
"""
import time

import github
import gitlab as gitlab_mod
import coverage as cov
import grounding
import hunk_evidence

from core.config import GITHUB_API
from core.deps import (
    _fetch_repo_snapshot_files, _implementation_repo_docs, _oid, _repo_compare,
    _repo_get_commit, _repo_list_branches, _repo_list_commits, current_llm, jira_client, project_github_token, project_gitlab_token,
)
from core.logging_setup import get_logger
from core import state
from core.state import SYNC, record_sync_error, store  # noqa: F401  (bare name-imports are safe:
                                     # both are mutated in place, never rebound)

from workers.registry import JOB_WORKERS, run_tracked

log = get_logger("code_coverage")


def _pr_coverage(pr_id, pr_doc, files, fid):
    """Grounded + implementation-verified PR coverage for one mapped PR (see _diff_coverage),
    saved against the PR."""
    res = _diff_coverage(pr_doc, files, fid)
    store.save_coverage(pr_id, fid, res["covered"], res["dev_test_files"], res["confidence"],
                        notice=res["notice"])
    return res


def _diff_coverage(pr_doc, files, fid):
    """Which of the feature's cases a diff implements. Used for a PR and for a branch's
    changes on top of the default branch (pr_doc then describes the branch).

    Implementation coverage (does the PR's PRODUCTION code build each case?) is computed by the
    grounded tiers first (endpoint/symbol with file:line evidence), then an implementation-focused
    LLM verify on the remainder. Automation (dev-test) signal is tracked separately. Test-only PRs
    are flagged and get no implementation-coverage number.
    """
    cases = store.cases_brief(store.feature_test_case_ids(fid))
    prod, test_files, infra = grounding.classify_diff_files(files)
    dev_test_files = test_files
    if not cases:
        return {"covered": [], "dev_test_files": dev_test_files, "confidence": 0.0, "notice": ""}
    if grounding.is_test_only(files):
        return {"covered": [], "dev_test_files": dev_test_files, "confidence": 0.0, "notice": "test_only_pr"}

    prod_set = set(prod)
    prod_files = [f for f in files if f["filename"] in prod_set]
    pseudo = [{"repo": pr_doc.get("repo_full_name"), "sha": str(pr_doc.get("number")),
               "url": pr_doc.get("url"), "message": pr_doc.get("title", ""), "files": prod_files}]
    # Cross-file dependency evidence (contracts.py): fetch the rest of the repo at the PR's
    # head branch so a producer/consumer contract break can be found even when the consumer
    # is a file this PR's own diff never touched. Best-effort — see
    # _fetch_repo_snapshot_files; a fetch failure (no PAT, network error, etc.) silently
    # degrades to the original diff-only behaviour rather than failing this PR's coverage run.
    repo_files = []
    repo_doc = store.get_repo(pr_doc["repo_id"]) if pr_doc.get("repo_id") else None
    if repo_doc:
        repo_files = _fetch_repo_snapshot_files(repo_doc, pr_doc.get("head_ref") or "")
    # Grounding gives SCOPE (which cases the PR touches, with file:line evidence) — NOT a verdict.
    gm = grounding.match_commit_changes(pseudo, cases, repo_files=repo_files)
    # The LLM decides the actual verdict over ALL cases: does the diff IMPLEMENT the behaviour?
    llm_v = {}
    llm_error = ""
    if prod_files:
        res = cov.verify_pr_implementation(current_llm(), pr_doc, prod_files, cases,
                                           repo_files=repo_files)
        llm_v = {x["test_case_id"]: x for x in res.get("covered", [])}
        llm_error = res.get("error") or ""
    by_id = {c["id"]: c for c in cases}
    # A case that names `GET /api/v2/search` is not implemented by a PR whose route is
    # `GET /v1/search`: another API version is another endpoint. The function-name tiers of
    # the grounded matching can still pair them ("searchProducts" is in both), so a case in
    # this position is left out here, whatever matched or the model said.
    pr_endpoints = hunk_evidence.diff_endpoints(prod_files)
    other_version = {cid for cid, case in by_id.items()
                     if hunk_evidence.endpoint_status(case, pr_endpoints) == "conflict"}
    covered = []
    for cid in by_id:
        if cid in other_version:
            continue
        m = gm["matches"].get(cid)     # grounded scope hit (endpoint/symbol) or None
        v = llm_v.get(cid)             # LLM verdict or None
        if v and v.get("status") == "covered":
            status = "covered"          # only the LLM confirming implementation earns "covered"
        elif m or (v and v.get("status") == "partial"):
            status = "partial"          # in scope (code touched) but implementation not confirmed
        else:
            continue                    # neither touched nor implemented → not covered
        covered.append({
            "test_case_id": cid, "status": status,
            "tier": (m.get("tier") if m else 5),
            "confidence": (v.get("confidence") if v else (m.get("confidence") if m else None)),
            "signal_type": (m.get("signal_type") if m else "ai"),
            "signal": (m.get("signal") if m else None),
            "evidence": (m.get("evidence") if m else []),
            "rationale": (v.get("rationale") if v else
                          "PR changes touch code relevant to this case; specific implementation not confirmed"),
            # the numbered hunks the verdict rests on (hunk_evidence.py), so a reviewer can
            # open exactly that code; empty when the status comes from the grounded match alone
            "hunks": (v.get("hunks") or []) if v else [],
            **({"hunk_notes": v["hunk_notes"]} if v and v.get("hunk_notes") else {}),
            "by_dev_test": False})
    dev_ids = grounding.dev_tested_cases(dev_test_files, cases)
    for c in covered:
        if c["test_case_id"] in dev_ids:
            c["by_dev_test"] = True
    overall = max([c["confidence"] for c in covered if c.get("confidence") is not None], default=0.0)
    # When the model could not be reached, the verdicts above are only the grounded
    # "partial" fallback: say so instead of letting it read as a real 0%.
    return {"covered": covered, "dev_test_files": dev_test_files, "confidence": overall,
            "notice": "llm_failed" if llm_error else "", "error": llm_error}


def _gitlab_mr_to_pr_shape(mr: dict, changes: dict) -> tuple[dict, list]:
    """Translate a GitLab MR + changes payload into the GitHub-PR-ish dict and
    file list that the rest of ingest_pr already understands."""
    iid = mr.get("iid") or 0
    pseudo_pr = {
        "number": iid,
        "title": mr.get("title") or "",
        "body": mr.get("description") or "",
        "user": {"login": (mr.get("author") or {}).get("username") or ""},
        "head": {"ref": mr.get("source_branch") or "",
                 "sha": mr.get("sha") or mr.get("last_commit_sha") or ""},
        "state": "merged" if mr.get("merged_at") else (mr.get("state") or "opened"),
        "html_url": mr.get("web_url") or "",
        "updated_at": mr.get("updated_at") or "",
        "merged_at": mr.get("merged_at"),
    }
    files = []
    for ch in (changes.get("changes") or [])[:50]:
        path = ch.get("new_path") or ch.get("old_path") or ""
        if not path:
            continue
        status = ("added" if ch.get("new_file") else
                  "removed" if ch.get("deleted_file") else
                  "renamed" if ch.get("renamed_file") else
                  "modified")
        diff = (ch.get("diff") or "")[:1500]
        adds = sum(1 for ln in diff.splitlines()
                   if ln.startswith("+") and not ln.startswith("+++"))
        dels = sum(1 for ln in diff.splitlines()
                   if ln.startswith("-") and not ln.startswith("---"))
        files.append({"filename": path, "status": status,
                      "additions": adds, "deletions": dels, "patch": diff})
    return pseudo_pr, files


def _fetch_pr_and_files(repo: dict, pr_number: int) -> tuple[dict, list, str]:
    """Provider-aware fetch. Returns (pr_dict, files, head_sha)."""
    provider = (repo.get("git_provider") or "github").lower()
    pid = repo.get("project_id")
    if provider == "gitlab":
        token = project_gitlab_token(pid)
        if not token:
            raise RuntimeError("no GitLab PAT configured for this project")
        client = gitlab_mod.GitLab(token)
        mr = client.get_mr(repo["full_name"], pr_number)
        changes = client.get_mr_changes(repo["full_name"], pr_number)
        pr, files = _gitlab_mr_to_pr_shape(mr, changes)
        return pr, files, (pr.get("head") or {}).get("sha", "")
    # GitHub default
    token = project_github_token(pid)
    if not token:
        raise RuntimeError("no GitHub PAT configured for this project")
    client = github.GitHub(token, GITHUB_API)
    pr = client.get_pull(repo["owner"], repo["name"], pr_number)
    files = client.get_pull_files(repo["owner"], repo["name"], pr_number)
    return pr, files, (pr.get("head") or {}).get("sha", "")


def ingest_pr(repo: dict, pr: dict, feature_id_override: str | None = None):
    """Fetch a PR's files, store it, auto-map to a feature (unless overridden),
    review coverage, and persist a `code_coverage_runs` row.

    When `feature_id_override` is provided (manual run from a specific feature
    page), we PIN the run to that feature and skip the LLM/heuristic mapping —
    so the run shows up on the feature the user was on, every time."""
    owner, name = repo["owner"], repo["name"]
    number = pr["number"]
    provider = (repo.get("git_provider") or "github").lower()
    head_sha = ""
    head = pr.get("head") or {}
    if isinstance(head, dict):
        head_sha = head.get("sha", "") or ""
    head_ref = (pr.get("head") or {}).get("ref", "") if isinstance(pr.get("head"), dict) else pr.get("head_ref", "")

    # ---- Phase 1: register the PR + a RUNNING coverage row UP FRONT -----------
    # Done before fetching files / running the LLM (the slow parts) so the UI
    # shows "gap analysis running" the moment the webhook lands. Mapping only
    # needs the PR title/body, which the webhook payload already carries.
    base_doc = {
        "project_id": repo["project_id"], "repo_id": repo["id"],
        "repo_full_name": repo["full_name"], "number": number,
        "title": pr.get("title"), "author": (pr.get("user") or {}).get("login"),
        "head_ref": head_ref, "state": "merged" if pr.get("merged_at") else pr.get("state"),
        "url": pr.get("html_url"), "body": pr.get("body"),
        "updated_at": pr.get("updated_at"), "merged_at": pr.get("merged_at"),
    }
    pr_id = store.upsert_pr(base_doc)
    SYNC["ingested"] += 1

    # Manual runs from a specific feature page pin to that feature; otherwise
    # preserve an existing manual assignment before falling back to auto-map.
    if feature_id_override:
        fid, score, method = feature_id_override, 1.0, "manual"
    else:
        prev = store.prs.find_one({"_id": _oid(pr_id)},
                                  {"mapping_method": 1, "feature_id": 1, "mapping_confidence": 1})
        if prev and prev.get("mapping_method") == "manual" and prev.get("feature_id"):
            fid, score, method = prev["feature_id"], prev.get("mapping_confidence", 1.0), "manual"
        else:
            fid, score, method = cov.map_pr_to_feature(
                store, jira_client(), base_doc, repo["project_id"])
    store.set_pr_mapping(pr_id, fid, score, method)
    if fid:
        # Unmapped PRs are logged by resolve_pr_mapping() below, with their semantic result.
        log.info("[pr-map] %s#%s method=%s confidence=%.2f feature=%s",
                 repo["full_name"], number, method, score, fid)

    feature = store.get_feature(fid) if fid else None
    version = (feature or {}).get("version", 1) if feature else None
    run_id = store.create_code_coverage_run({
        "project_id": repo["project_id"],
        "feature_id": fid,
        "feature_version": version,
        "pr_id": pr_id,
        "repo_id": repo["id"],
        "repo_full_name": repo["full_name"],
        "git_provider": repo.get("git_provider", "github"),
        "pr_number": number,
        "pr_title": pr.get("title", ""),
        "pr_branch": head_ref,
        "pr_url": pr.get("html_url"),
        "head_sha": head_sha,
        "source": "webhook",
        "confidence": method,
        "mapping_score": score,
        "status": "running",
    })

    # ---- Phase 2: fetch changed files (slow / network) ------------------------
    files = pr.get("_files")  # caller may pre-fetch (provider dispatch)
    if files is None:
        try:
            if provider == "gitlab":
                fetched_pr, files, fetched_head_sha = _fetch_pr_and_files(repo, number)
                head_sha = fetched_head_sha or head_sha
                if fetched_pr:
                    pr = {**fetched_pr, **pr}
            else:
                token = project_github_token(repo.get("project_id"))
                files = github.GitHub(token, GITHUB_API).get_pull_files(owner, name, number)
        except Exception as e:  # noqa: BLE001
            files = []
            record_sync_error(f"{repo['full_name']}#{number} files: {e}")
    if files is None:
        files = []

    # Enrich the PR row now that files (and, for GitLab, richer PR data) exist.
    head_ref = (pr.get("head") or {}).get("ref", "") if isinstance(pr.get("head"), dict) else pr.get("head_ref", head_ref)
    doc = {
        **base_doc,
        "title": pr.get("title"), "head_ref": head_ref,
        "state": "merged" if pr.get("merged_at") else pr.get("state"),
        "url": pr.get("html_url"), "body": pr.get("body"),
        "changed_files": [f["filename"] for f in files],
        "additions": sum(f["additions"] for f in files),
        "deletions": sum(f["deletions"] for f in files),
        "updated_at": pr.get("updated_at"), "merged_at": pr.get("merged_at"),
    }
    store.upsert_pr(doc)

    # Providers whose webhook payload lacked title/body (e.g. GitLab) may have
    # missed the provisional mapping; re-map now that the PR is enriched and move
    # the (already-visible) running row onto the resolved feature. The keyword tiers
    # run first; only when they find nothing is a semantic suggestion computed (issue
    # #54). It is recorded on the PR but, unless explicitly opted in, does not map the
    # PR, so coverage accounting is unchanged.
    if not feature_id_override and method != "manual" and not fid:
        resolved = cov.resolve_pr_mapping(store, jira_client(), doc, repo["project_id"],
                                          embedder=state.embedder)
        fid, score, method = resolved["feature_id"], resolved["confidence"], resolved["method"]
        store.set_pr_suggestion(pr_id, resolved["suggestion"])
        if fid:
            store.set_pr_mapping(pr_id, fid, score, method)
            feature = store.get_feature(fid)
            version = (feature or {}).get("version", 1) if feature else None
            store.update_code_coverage_run(run_id, feature_id=fid, feature_version=version,
                                           confidence=method, mapping_score=score,
                                           head_sha=head_sha)
        else:
            store.update_code_coverage_run(run_id, head_sha=head_sha)
    elif head_sha:
        store.update_code_coverage_run(run_id, head_sha=head_sha)

    if fid:
        SYNC["mapped"] += 1
        cases = store.cases_brief(store.feature_test_case_ids(fid))
        if cases:
            try:
                result = _pr_coverage(pr_id, doc, files, fid)
                # Only a confirmed "covered" verdict counts. A "partial" entry (code in
                # scope, implementation not confirmed) is kept in result.covered but is
                # reported separately and stays a gap (#291).
                counts = cov.coverage_counts(result.get("covered", []), len(cases))

                # Cross-version comparison vs the previous done run on this feature.
                prev = store.previous_done_run_for_feature(fid, exclude_id=run_id)
                comparison = cov.diff_runs(prev, result.get("covered", []))

                # Code changes that didn't map to any covered/partial test case.
                unmapped = cov.compute_unmapped_changes(files, result.get("covered", []))

                store.update_code_coverage_run(run_id,
                    status="done",
                    completed_at=time.time(),
                    tests_total=len(cases),
                    tests_covered=counts["tests_covered"],
                    tests_partial=counts["tests_partial"],
                    gaps_found=counts["gaps_found"],
                    result={"covered": result.get("covered", []),
                            "dev_test_files": result.get("dev_test_files", []),
                            "confidence": result.get("confidence", 0.0),
                            "notice": result.get("notice", ""),
                            "changed_files": [f["filename"] for f in files][:50],
                            "comparison": comparison,
                            "unmapped_changes": unmapped})
            except Exception as e:  # noqa: BLE001
                store.update_code_coverage_run(run_id, status="failed",
                                               error=str(e)[:300],
                                               completed_at=time.time())
        else:
            store.update_code_coverage_run(run_id, status="done",
                                           completed_at=time.time(),
                                           tests_total=0, tests_covered=0,
                                           result={"no_cases": True})
    else:
        store.update_code_coverage_run(run_id, status="done",
                                       completed_at=time.time(),
                                       tests_total=0, tests_covered=0,
                                       result={"unmatched": True,
                                               "mapping_score": score})
    # Coverage trend history (issue #45): a completed PR ingestion ("code
    # analysis") is one of the events worth a point-in-time snapshot.
    try:
        store.save_coverage_snapshot(repo["project_id"], "code_analysis",
                                     commit_sha=head_sha or None)
    except Exception as snap_e:  # noqa: BLE001
        log.warning("[coverage-snapshot] skipped: %s", snap_e)
    return pr_id


def ingest_pr_tracked(repo, pr, feature_id_override=None):
    """``ingest_pr`` wrapped so its webhook/poller/sync-driven LLM + embedding
    cost is captured as a job in Usage & Cost. Use ONLY from non-job threads
    (the manual code_coverage worker already records via launch_job)."""
    num = (pr or {}).get("number")
    label = f"PR coverage · {repo.get('full_name', '')}#{num}"
    return run_tracked("pr_coverage",
                       lambda: ingest_pr(repo, pr, feature_id_override),
                       label=label, project_id=repo.get("project_id"))


def _code_coverage_worker(jid, params):
    """Manual PR/MR coverage run, provider-aware. Dispatches GitHub vs GitLab
    by repo.git_provider so a GitLab MR doesn't hit the GitHub API."""
    repo_id = params["repo_id"]
    pr_number = int(params["pr_number"])
    store.update_job_progress(jid, "Fetching PR…", 10)
    repo = store.get_repo(repo_id)
    if not repo:
        store.update_job(jid, status="failed", stage="error", error="repo not found")
        return
    try:
        pr, files, _sha = _fetch_pr_and_files(repo, pr_number)
    except Exception as e:  # noqa: BLE001
        store.update_job(jid, status="failed", stage="error", error=str(e)[:200])
        return
    pr["_files"] = files     # avoid re-fetching in ingest_pr
    store.update_job_progress(jid, "Running LLM coverage…", 40)
    # PIN to the user's chosen feature on manual runs.
    pr_id = ingest_pr(repo, pr, feature_id_override=params.get("feature_id"))
    store.update_job_progress(jid, "Persisting…", 90)
    store.merge_job_result(jid, pr_id=pr_id, repo_full_name=repo["full_name"])


JOB_WORKERS["code_coverage"] = _code_coverage_worker


# Branches judged per scan: each one costs a compare call and an LLM verify.
TICKET_BRANCH_LIMIT = 25   # an epic's child tickets bring their own branches
TICKET_PR_LINK_LIMIT = 20  # existing unlinked PRs judged per run when they name a child ticket
# Commits read per branch (one API call each), newest kept.
TICKET_BRANCH_MAX_COMMITS = 60
# Patch text kept per file. The verifier picks the best hunks per case within its own
# prompt budget (hunk_evidence.PROMPT_HUNK_BUDGET), so a longer patch gives it the right
# hunk to cite instead of a cut-off one; the prompt does not grow with it.
TICKET_PATCH_CHARS = 20000
# How far back the default branch is searched for commits that name the ticket.
TICKET_MAIN_DAYS = 90


def _ticket_commit_files(repo: dict, commits: list, key) -> tuple[list, int]:
    """The files changed by the branch commits that mention the ticket (all of the branch's
    commits when none do), merged by path with the newest change kept. A branch often
    carries other work merged into it, so its whole diff would credit this feature with
    that work too; and GitHub's compare lists at most 300 files.
    Returns (files, number of ticket commits)."""
    # Merge commits bring other branches' work in ("Merge origin/staging into FD-1368"
    # names the ticket too), so they never count.
    commits = [c for c in commits if not c.get("merge")]
    keys = [key] if isinstance(key, str) else list(key)   # one ticket, or an epic and its children
    own = [c for c in commits if any(cov.contains_token(c.get("message", ""), k) for k in keys)]
    picked = (own or commits)[-TICKET_BRANCH_MAX_COMMITS:]
    by_path = {}
    for c in reversed(picked):                     # newest first: first seen wins
        for f in _repo_get_commit(repo, c["sha"], max_files=300, patch_chars=TICKET_PATCH_CHARS):
            if f.get("filename") and f["filename"] not in by_path:
                by_path[f["filename"]] = f
    return list(by_path.values()), len(own)


def _branch_url(repo: dict, branch: str) -> str:
    import urllib.parse
    if (repo.get("git_provider") or "github").lower() == "gitlab":
        base = (repo.get("web_url") or repo.get("url") or "").rstrip("/")
        return f"{base}/-/tree/{urllib.parse.quote(branch, safe='/')}" if base else ""
    return f"https://github.com/{repo['full_name']}/tree/{urllib.parse.quote(branch, safe='/')}"


def _ticket_branches_worker(jid, params):
    """Find branches named after the feature's Jira ticket(s) in the project's implementation
    repos and judge each branch's own changes (on top of the default branch) against the
    feature's cases, like a PR. Covers work on branches that has no PR yet. A branch with
    nothing left to merge is recorded as merged: its code is on the default branch, which
    the code analysis (Mind Map) judges."""
    fid = params["feature_id"]
    feature = store.get_feature(fid)
    if not feature:
        raise RuntimeError("feature not found")
    own_keys = cov.feature_ticket_keys(feature)
    if not own_keys:
        store.merge_job_result(jid, branches=[], note="this feature is not linked to a Jira ticket")
        return
    # An epic counts with its child tickets: their PRs, branches and commits are this
    # feature's work too. Read them fresh from Jira (kept from the last run if Jira fails).
    store.update_job(jid, stage=f"reading the child tickets of {', '.join(own_keys)} from Jira")
    cov.refresh_ticket_children(store, feature, jira_client())
    keys = cov.feature_all_ticket_keys(feature)
    repos = [{**r, "id": str(r["_id"])} for r in _implementation_repo_docs(feature["project_id"])]
    found, keep, errors, listed = [], [], [], []
    # A re-run picks up where the last one left off instead of paying for everything again:
    #   "changed" (default): skip a branch already judged without error whose head has not
    #                        moved, and main when its ticket commits are the same, as long
    #                        as the feature's test cases are also unchanged;
    #   "failed": only what failed or was never judged; already-judged work is kept as is;
    #   "all" (force): judge everything again.
    mode = "failed" if params.get("only_failed") else "all" if params.get("force") else "changed"
    prev = {(d.get("repo_id"), d.get("branch")): d for d in store.list_branch_coverage(fid)}
    cases_fp = _cases_signature(fid)
    skipped = 0
    retried_prs = _retry_failed_prs(jid, fid, repos, errors)
    linked_prs = [] if mode == "failed" else _link_ticket_prs(jid, fid, feature, repos, errors)
    for repo in repos:
        store.update_job(jid, stage=f"listing branches — {repo['full_name']}")
        try:
            names = _repo_list_branches(repo)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{repo['full_name']}: {e}")
            continue
        listed.append(repo["id"])
        default = repo.get("default_branch") or "main"
        for b in names:
            key = cov.branch_ticket_key(b, keys)
            if key and b != default:
                found.append((repo, b, key, default))
    if len(found) > TICKET_BRANCH_LIMIT:
        errors.append(f"{len(found)} branches match {', '.join(keys)}; "
                      f"only the first {TICKET_BRANCH_LIMIT} were analysed")
        found = found[:TICKET_BRANCH_LIMIT]
    summary = []
    # The default branch first: the ticket's work that is already merged, read from the
    # commits there that name the ticket (squash merges and direct pushes included).
    for repo in repos:
        if repo["id"] not in listed:
            continue
        default = repo.get("default_branch") or "main"
        keep.append((repo["id"], default))
        store.update_job_progress(jid, f"reading {', '.join(keys)} commits on "
                                       f"{repo['full_name']}@{default}", 5)
        res = _judge_default_branch(fid, feature, repo, default, keys, errors,
                                    prev=prev.get((repo["id"], default)), mode=mode,
                                    cases_fp=cases_fp)
        skipped += res.get("status") == "unchanged"
        summary.append(res)
    for i, (repo, branch, key, default) in enumerate(found):
        keep.append((repo["id"], branch))
        store.update_job_progress(jid, f"analysing {repo['full_name']}@{branch}",
                                  10 + int(80 * i / max(1, len(found))))
        row = {"project_id": feature["project_id"], "repo_full_name": repo["full_name"],
               "ticket_key": key, "base": default, "url": _branch_url(repo, branch),
               "cases_fp": cases_fp}
        try:
            cmp = _repo_compare(repo, default, branch)
        except Exception as e:  # noqa: BLE001
            store.save_branch_coverage(fid, repo["id"], branch,
                                       {**row, "status": "failed", "error": str(e)[:300], "covered": []})
            errors.append(f"{repo['full_name']}@{branch}: {e}")
            continue
        row.update(ahead_by=cmp["ahead_by"], behind_by=cmp["behind_by"], head_sha=cmp["head_sha"])
        before = prev.get((repo["id"], branch))
        if _unchanged(before, mode, cases_fp, before and before.get("head_sha") == cmp["head_sha"]):
            summary.append({"branch": branch, "status": "unchanged"})
            skipped += 1
            continue
        if not cmp["ahead_by"]:
            store.save_branch_coverage(fid, repo["id"], branch,
                                       {**row, "status": "merged", "error": "", "covered": []})
            summary.append({"branch": branch, "status": "merged"})
            continue
        try:
            files, ticket_commits = _ticket_commit_files(repo, cmp.get("commits") or [], key)
        except Exception as e:  # noqa: BLE001
            store.save_branch_coverage(fid, repo["id"], branch,
                                       {**row, "status": "failed", "error": str(e)[:300], "covered": []})
            errors.append(f"{repo['full_name']}@{branch}: {e}")
            continue
        row.update(ticket_commits=ticket_commits, files_judged=len(files),
                   changed_files=[f["filename"] for f in files][:100])
        if not files:
            store.save_branch_coverage(fid, repo["id"], branch, {
                **row, "status": "failed", "covered": [],
                "error": "the branch's commits changed no files that could be read"})
            summary.append({"branch": branch, "status": "failed"})
            continue
        pseudo = {"repo_full_name": repo["full_name"], "repo_id": repo["id"],
                  "number": f"branch {branch}", "title": f"{key}: branch {branch}",
                  "body": "", "head_ref": branch, "url": row["url"]}
        try:
            res = _diff_coverage(pseudo, files, fid)
        except Exception as e:  # noqa: BLE001
            store.save_branch_coverage(fid, repo["id"], branch,
                                       {**row, "status": "failed", "error": str(e)[:300], "covered": []})
            errors.append(f"{repo['full_name']}@{branch}: {e}")
            continue
        store.save_branch_coverage(fid, repo["id"], branch, {
            **row, "status": "done", "error": res.get("error", ""), "covered": res["covered"],
            "dev_test_files": res["dev_test_files"], "notice": res["notice"]})
        if res.get("error"):
            errors.append(f"{repo['full_name']}@{branch}: {res['error']}")
        summary.append({"branch": branch, "status": "done",
                        "covered": sum(1 for c in res["covered"] if c.get("status") == "covered")})
    # Rows of repos whose branches could not be listed are kept as they were.
    store.drop_branch_coverage_except(fid, keep, repo_ids=listed)
    store.merge_job_result(jid, ticket_keys=keys, branches=summary, errors=errors,
                           linked_prs=linked_prs, retried_prs=retried_prs,
                           skipped_unchanged=skipped, mode=mode,
                           note="" if found else f"no branches named after {', '.join(own_keys)}"
                                                 f"{' or its child tickets' if len(keys) > len(own_keys) else ''}")


def _settled(row) -> bool:
    """A stored branch/main result that needs no redo: judged, and the model answered."""
    return bool(row) and row.get("status") in ("done", "none", "merged") and not row.get("error")


def _cases_signature(fid) -> str:
    """A hash of the feature's test cases as they are now (which cases, and their text).
    A branch judged against other cases must be judged again, even if its code is the
    same: cases added or edited within the same version would otherwise never be checked."""
    import hashlib
    import json
    from bson import ObjectId
    ids = sorted(str(i) for i in store.feature_test_case_ids(fid))
    docs = {str(d["_id"]): d for d in store.cases.find(
        {"_id": {"$in": [ObjectId(i) for i in ids if ObjectId.is_valid(i)]}},
        {"title": 1, "steps": 1, "expected_result": 1, "preconditions": 1, "updated_at": 1})}
    rows = [[i, (docs.get(i) or {}).get("updated_at"), (docs.get(i) or {}).get("title"),
             (docs.get(i) or {}).get("steps"), (docs.get(i) or {}).get("expected_result"),
             (docs.get(i) or {}).get("preconditions")] for i in ids]
    return hashlib.sha1(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


def _unchanged(prev, mode, cases_fp, same_code) -> bool:
    """Whether a stored result can be kept instead of judging again (see the modes in
    _ticket_branches_worker): only a settled result, and in "changed" mode only when
    neither the code nor the feature's test cases changed since."""
    if not _settled(prev):
        return False
    if mode == "failed":
        return True
    return mode == "changed" and same_code and prev.get("cases_fp") == cases_fp


def _retry_failed_prs(jid, fid, repos, errors):
    """Judge again the PRs linked to this feature whose last coverage run could not reach
    the model (notice "llm_failed"). Returns the PR numbers retried."""
    by_repo = {r["id"]: r for r in repos}
    todo = []
    for pr in store.list_prs(feature_id=fid):
        if pr.get("excluded") or pr.get("repo_id") not in by_repo:
            continue
        doc = store.coverage.find_one({"pr_id": pr["id"]}, {"notice": 1}) or {}
        if doc.get("notice") == "llm_failed":
            todo.append(pr)
    done = []
    for i, pr in enumerate(todo[:TICKET_PR_LINK_LIMIT]):
        repo = by_repo[pr["repo_id"]]
        store.update_job_progress(jid, f"retrying PR #{pr.get('number')} (the model could not be reached last time)", 1)
        try:
            _, files, _ = _fetch_pr_and_files(repo, pr["number"])
            _pr_coverage(pr["id"], pr, files, fid)
            done.append(pr.get("number"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{repo['full_name']}#{pr.get('number')}: {e}")
    return done


def _link_ticket_prs(jid, fid, feature, repos, errors):
    """Link PRs already pulled in but not linked to any feature when they now map to this
    one (e.g. a child ticket of its epic in the branch name), and judge their coverage.
    Returns the PR numbers linked."""
    by_repo = {r["id"]: r for r in repos}
    todo = []
    for pr in store.list_prs(project_id=feature["project_id"]):
        if pr.get("feature_id") or pr.get("excluded") or pr.get("repo_id") not in by_repo:
            continue
        mapped, conf, method = cov.map_pr_to_feature(store, None, pr, feature["project_id"])
        if mapped == fid:
            todo.append((pr, conf, method))
    if len(todo) > TICKET_PR_LINK_LIMIT:
        errors.append(f"{len(todo)} unlinked PRs name these tickets; only the newest "
                      f"{TICKET_PR_LINK_LIMIT} were linked this run")
        todo = todo[:TICKET_PR_LINK_LIMIT]
    linked = []
    for i, (pr, conf, method) in enumerate(todo):
        repo = by_repo[pr["repo_id"]]
        store.update_job_progress(jid, f"linking PR #{pr.get('number')} ({method})",
                                  2 + int(3 * i / max(1, len(todo))))
        try:
            _, files, _ = _fetch_pr_and_files(repo, pr["number"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"{repo['full_name']}#{pr.get('number')}: {e}")
            continue
        store.set_pr_mapping(pr["id"], fid, conf, method)
        try:
            _pr_coverage(pr["id"], pr, files, fid)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{repo['full_name']}#{pr.get('number')}: {e}")
        linked.append(pr.get("number"))
    return linked


def _judge_default_branch(fid, feature, repo, default, keys, errors, prev=None, mode="all",
                          cases_fp=None):
    """Judge the commits on the default branch that name the ticket, like a branch."""
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(days=TICKET_MAIN_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = {"project_id": feature["project_id"], "repo_full_name": repo["full_name"],
           "ticket_key": keys[0], "base": default, "url": _branch_url(repo, default),
           "kind": "default", "ahead_by": 0, "behind_by": 0, "cases_fp": cases_fp}
    try:
        raw = _repo_list_commits(repo, since, ref=default, per_page=100, pages=10)
        commits = [{"sha": c.get("sha") or "",
                    "message": (c.get("commit") or {}).get("message") or "",
                    "merge": len(c.get("parents") or []) > 1} for c in reversed(raw)]
        commits = [c for c in commits
                   if any(cov.contains_token(c["message"], k) for k in keys)]
        shas = sorted(c["sha"] for c in commits if not c["merge"])
        row["ticket_shas"] = shas
        # Nothing new on main for these tickets since a run that worked: keep that result.
        if _unchanged(prev, mode, cases_fp, prev and prev.get("ticket_shas") == shas):
            return {"branch": default, "status": "unchanged"}
        files = []
        if commits:
            files, _own = _ticket_commit_files(repo, commits, keys)
    except Exception as e:  # noqa: BLE001
        store.save_branch_coverage(fid, repo["id"], default,
                                   {**row, "status": "failed", "error": str(e)[:300], "covered": []})
        errors.append(f"{repo['full_name']}@{default}: {e}")
        return {"branch": default, "status": "failed"}
    row.update(ticket_commits=len([c for c in commits if not c["merge"]]),
               files_judged=len(files), changed_files=[f["filename"] for f in files][:100])
    if not files:
        store.save_branch_coverage(fid, repo["id"], default, {
            **row, "status": "none", "error": "", "covered": []})
        return {"branch": default, "status": "none"}
    pseudo = {"repo_full_name": repo["full_name"], "repo_id": repo["id"],
              "number": f"{', '.join(keys)} on {default}",
              "title": f"{', '.join(keys)}: merged commits on {default}",
              "body": "", "head_ref": default, "url": row["url"]}
    try:
        res = _diff_coverage(pseudo, files, fid)
    except Exception as e:  # noqa: BLE001
        store.save_branch_coverage(fid, repo["id"], default,
                                   {**row, "status": "failed", "error": str(e)[:300], "covered": []})
        errors.append(f"{repo['full_name']}@{default}: {e}")
        return {"branch": default, "status": "failed"}
    if res.get("error"):
        errors.append(f"{repo['full_name']}@{default}: {res['error']}")
    store.save_branch_coverage(fid, repo["id"], default, {
        **row, "status": "done", "error": res.get("error", ""), "covered": res["covered"],
        "dev_test_files": res["dev_test_files"], "notice": res["notice"]})
    return {"branch": default, "status": "done",
            "covered": sum(1 for c in res["covered"] if c.get("status") == "covered")}


JOB_WORKERS["ticket_branches"] = _ticket_branches_worker
