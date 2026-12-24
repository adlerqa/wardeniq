"""The GitHub polling loop (`poller`), its per-repo sync step (`sync_repo`),
and the webhook signature/action-filter helpers shared by the GitHub/GitLab
webhook route handlers.

Moved out of main.py (Phase 4 of docs/dev/REFACTOR_PLAN.md). `poller` is started
exactly once per process by main.py's lifespan handler
(`threading.Thread(target=poller, daemon=True).start()`) — this module only
defines the loop, it does not start any threads itself.

The `/api/webhook/*` route handlers stay in main.py until Phase 6 (this phase
moves only the logic they call — signature verification and the accepted-
action sets — so that later extraction is a thin wrapper, per
docs/dev/REFACTOR_PLAN.md section 12 item 4). main.py re-imports `_ACCEPTED_GH_ACTIONS`,
`_ACCEPTED_GL_ACTIONS`, and `_verify_github_signature` from this module.

Signature logic is kept byte-identical to the original — `hmac.compare_digest`
is a constant-time comparison; do not "simplify" it to `==`.
"""
import hashlib
import hmac
import time

import github

from core.config import GITHUB_API
from core.deps import _oid, current_poll_interval, project_github_token
from core.state import SYNC, SYNC_LOCK, record_sync_error, store  # noqa: F401  (bare name-imports are safe:
                                     # both are mutated in place, never rebound)

from workers.code_coverage_worker import ingest_pr_tracked


def sync_repo(rid: str):
    repo = next((r for r in store.repos.find({"_id": _oid(rid)})), None)
    if not repo:
        return
    repo = {**repo, "id": str(repo["_id"])}
    provider = (repo.get("git_provider") or "github").lower()
    if provider != "github":
        # GitLab MR polling is webhook-driven; skip in the poller.
        return
    # Count active syncs, not a boolean (#177): the Sync button and
    # repo-connect paths call sync_repo() directly in a thread, outside the
    # poller loop, so the dashboard note must show for those too — and a
    # counter keeps overlapping syncs from clearing each other's state.
    # The increment/decrement run under SYNC_LOCK: += 1 / -= 1 are not
    # atomic, so two threads racing could lose an update and leave the
    # counter off by one.
    with SYNC_LOCK:
        SYNC["running"] += 1
    try:
        try:
            token = project_github_token(repo.get("project_id"))
            # Ingest ALL PRs (including already-merged ones) — a feature may have
            # merged PRs from before it was tracked in wardenIQ. Users can exclude
            # individual PRs from Gap Analysis afterwards (see set_pr_excluded).
            # Paginate: a single per_page=30 page silently drops PRs on busy repos.
            # list_pulls is sorted by updated_at descending, so once a PR is no
            # newer than the last sync, no later page can hold anything new —
            # stop fetching instead of paging through the whole history on every
            # cycle (#178). A missing/unparseable timestamp maps to 0 and never
            # triggers the stop; last == 0 means "never synced", which must fetch
            # everything.
            last = repo.get("last_synced", 0)
            client = github.GitHub(token, GITHUB_API)
            pulls = []
            page = 1
            while True:
                batch = client.list_pulls(
                    repo["owner"], repo["name"], state="all", per_page=30, page=page)
                pulls.extend(batch)
                if len(batch) < 30:
                    break
                if last > 0 and any(
                        0 < _ts(pr.get("updated_at")) <= last for pr in batch):
                    break
                page += 1
        except Exception as e:  # noqa: BLE001
            record_sync_error(f"{repo['full_name']} list: {e}")
            return
        newest = last
        for pr in pulls:
            upd = _ts(pr.get("updated_at"))
            if upd <= last:
                continue
            try:
                ingested = ingest_pr_tracked(repo, pr)
            except Exception as e:  # noqa: BLE001
                record_sync_error(f"{repo['full_name']}#{pr.get('number')} ingest: {e}")
                continue
            if ingested is None:
                # run_tracked swallowed the failure and recorded the failed job;
                # it returns None exactly in that case (ingest_pr returns a pr_id
                # on success). Leave the cursor below this PR so the next cycle
                # retries it instead of skipping it forever.
                record_sync_error(
                    f"{repo['full_name']}#{pr.get('number')} ingest failed, will retry")
                continue
            newest = max(newest, upd)
        store.set_repo_synced(repo["id"], newest)
    finally:
        with SYNC_LOCK:
            SYNC["running"] -= 1


def _ts(iso):
    if not iso:
        return 0
    try:
        from datetime import datetime, timezone
        # GitHub timestamps are UTC ("...Z"). strptime() returns a naive
        # datetime and .timestamp() would read it as *local* time, shifting
        # every cursor by the server's UTC offset (and by an hour across a
        # daylight-saving change). Mark it as UTC first.
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
    except Exception:  # noqa: BLE001
        return 0


def poller():
    while True:
        # Resolved each loop so an in-app change to the interval takes effect next cycle.
        time.sleep(current_poll_interval())
        try:
            # Hold the counter for the whole cycle (sync_repo adds one more
            # per repo): between repos the count must not drop to 0, or the
            # dashboard note would flicker off mid-cycle.
            with SYNC_LOCK:
                SYNC["running"] += 1
            for r in store.repos_watching():
                sync_repo(str(r["_id"]))
            SYNC["last"] = time.time()
        except Exception as e:  # noqa: BLE001
            record_sync_error(f"poller: {e}")
        finally:
            with SYNC_LOCK:
                SYNC["running"] -= 1


_ACCEPTED_GH_ACTIONS = {"opened", "synchronize", "reopened"}
_ACCEPTED_GL_ACTIONS = {"open", "update", "reopen"}


def _verify_github_signature(secret: str, raw_body: bytes, sig_header: str) -> bool:
    if not secret or not sig_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig_header)
