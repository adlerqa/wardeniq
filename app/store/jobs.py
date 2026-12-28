"""Background job bookkeeping: create/update/progress/result, listing, and the
orphaned/stale sweeps used by background/schedulers.py.

Moved out of store.py (Phase 5 of docs/dev/REFACTOR_PLAN.md).
"""

import time

from bson import ObjectId

from core.logging_setup import get_logger

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # mypy-only: gives this mixin visibility into the collection attributes and
    # cross-mixin helpers that store/__init__.py's Store actually composes in at
    # runtime (BaseStore.__init__ sets self.projects/self.cases/etc; other mixins
    # add their own methods). At runtime this mixin still inherits only `object`
    # (see the `else` branch) — Store's own MRO (store/__init__.py) is what really
    # provides these at runtime, unchanged from before this TYPE_CHECKING addition.
    from store.base import BaseStore as _Base
else:
    _Base = object

log = get_logger("jobs")


class JobsMixin(_Base):
    """No __init__: shares the collection attributes/state that store/base.py's
    BaseStore.__init__ sets up (composed last in store/__init__.py's Store MRO)."""

    def create_job(self, jtype, params, label="", project_id=None, feature_id=None):
        now = time.time()
        return str(self.db["jobs"].insert_one({
            "type": jtype, "label": label, "status": "running", "stage": "starting",
            "progress": 0, "logs": [{"stage": "starting", "progress": 0, "at": now}],
            "params": params, "result": {}, "error": None,
            "project_id": project_id, "feature_id": feature_id,
            "created_at": now, "updated_at": now, "progress_at": now}).inserted_id)

    def update_job(self, jid, **fields):
        now = time.time()
        fields["updated_at"] = now
        fields["progress_at"] = now
        self.db["jobs"].update_one({"_id": ObjectId(jid)}, {"$set": fields})
        stage = fields.get("stage")
        status = fields.get("status")
        progress = fields.get("progress")
        error = fields.get("error")
        parts = [f"job={jid}"]
        if status:
            parts.append(f"status={status}")
        if stage:
            parts.append(f"stage='{stage}'")
        if progress is not None:
            parts.append(f"progress={progress}%")
        if error:
            parts.append(f"error='{error}'")
        if len(parts) > 1:
            (log.error if error else log.info)(" ".join(parts))

    def beat_job_heartbeat(self, jid, stage=None):
        """Refresh `updated_at` (and optional stage caption) without advancing `progress_at`."""
        fields = {"updated_at": time.time()}
        if stage is not None:
            fields["stage"] = stage
        self.db["jobs"].update_one({"_id": ObjectId(jid)}, {"$set": fields})

    def update_job_progress(self, jid, stage, progress=None):
        now = time.time()
        fields = {"stage": stage, "updated_at": now, "progress_at": now}
        if progress is not None:
            fields["progress"] = max(0, min(100, int(progress)))
        self.db["jobs"].update_one(
            {"_id": ObjectId(jid)},
            {
                "$set": fields,
                "$push": {
                    "logs": {
                        "$each": [{"stage": stage, "progress": fields.get("progress"), "at": now}],
                        "$slice": -80,
                    }
                },
            },
        )
        prog_str = f" ({fields['progress']}%). Log saved." if progress is not None else ""
        log.info("job=%s %s%s", jid, stage, prog_str)

    def merge_job_result(self, jid, **fields):
        now = time.time()
        upd = {f"result.{k}": v for k, v in fields.items()}
        upd["updated_at"] = now
        upd["progress_at"] = now
        self.db["jobs"].update_one({"_id": ObjectId(jid)}, {"$set": upd})

    def get_job(self, jid):
        j = self.db["jobs"].find_one({"_id": ObjectId(jid)})
        if j:
            j["id"] = str(j.pop("_id"))
        return j

    def latest_job_for_feature(self, feature_id, types):
        """The newest job of one of `types` for a feature (without params), or None."""
        j = self.db["jobs"].find_one({"feature_id": feature_id, "type": {"$in": list(types)}},
                                     {"params": 0, "logs": 0}, sort=[("_id", -1)])
        if j:
            j["id"] = str(j.pop("_id"))
        return j

    def archive_jobs(self, query, project_name=None, feature_name=None):
        """Remove the jobs matching `query` when their project or feature is deleted,
        but keep the ones that spent tokens, so the Usage & Cost totals don't drop.

        A job that recorded usage, or is still running (it saves its usage when it
        finishes), stays as a small archived record: its params, logs and result are
        dropped, it gets `archived: True` and the names it belonged to, and job lists
        no longer show it. Every other matching job is deleted."""
        keep = {**query, "$or": [{"usage.total_tokens": {"$gt": 0}},
                                 {"status": {"$in": ["running", "queued"]}}]}
        names = {"archived": True, "archived_at": time.time()}
        if project_name:
            names["project_name"] = project_name
        if feature_name:
            names["feature_name"] = feature_name
        kept = self.db["jobs"].update_many(
            keep, {"$set": names, "$unset": {"params": "", "logs": "", "result": ""}})
        removed = self.db["jobs"].delete_many({**query, "archived": {"$ne": True}})
        return {"archived": kept.modified_count, "deleted": removed.deleted_count}

    # Project-wide jobs whose results can change any feature's coverage.
    COVERAGE_JOB_TYPES = ("codeanalysis", "analyze", "code_coverage", "pr_coverage",
                          "test_repo_scan")

    def feature_running_jobs(self, feature_id, project_id=None, max_idle=900):
        """Jobs still running that will change this feature's test cases or coverage:
        its own jobs (generation, ticket branches, test-repo scan, PR coverage) and
        project-wide coverage jobs. A job with no heartbeat for `max_idle` seconds is
        left out: the stale-job sweeper is about to fail it."""
        scope = [{"feature_id": feature_id}]
        if project_id:
            # Project-wide runs, not ones started for another feature (feature_id set).
            scope.append({"project_id": project_id, "feature_id": {"$in": [None, feature_id]},
                          "type": {"$in": list(self.COVERAGE_JOB_TYPES)}})
        q = {"status": "running", "archived": {"$ne": True},
             "updated_at": {"$gte": time.time() - max_idle}, "$or": scope}
        out = []
        for j in self.db["jobs"].find(q, {"type": 1, "label": 1, "stage": 1, "progress": 1,
                                          "created_at": 1, "feature_id": 1}).sort("_id", 1):
            out.append({"id": str(j["_id"]), "type": j.get("type"),
                        "label": j.get("label") or j.get("type"), "stage": j.get("stage"),
                        "progress": j.get("progress"), "created_at": j.get("created_at"),
                        "this_feature": j.get("feature_id") == feature_id})
        return out

    def list_jobs(self, limit=60, status=None, jtype=None):
        q = {"archived": {"$ne": True}}
        if status:
            q["status"] = status
        if jtype:
            q["type"] = jtype
        out = []
        for j in self.db["jobs"].find(q, {"params": 0}).sort("_id", -1).limit(limit):
            j["id"] = str(j.pop("_id"))
            out.append(j)
        return out

    def latest_job(self, project_id, jtype):
        """Most recent job of `jtype` for a project, or None. Used to explain an
        empty Mind Map result: the job's own diagnostics (note, per_repo) outlive
        the live watchJob() poll that first showed them."""
        j = self.db["jobs"].find_one(
            {"project_id": project_id, "type": jtype}, sort=[("_id", -1)]
        )
        if j:
            j["id"] = str(j.pop("_id"))
        return j

    def has_running_job(self, only_types=(), exclude_types=()):
        """The first job currently `status: "running"`, or None if idle. `only_types`
        restricts the lookup to those job types, `exclude_types` ignores them. Used by
        the migration idle check and the new-job guard (#111). Returns a small dict
        (string `id`; params/logs/result stripped -- callers only need enough to say
        *what* is running)."""
        q = {"status": "running"}
        types = {}
        if only_types:
            types["$in"] = list(only_types)
        if exclude_types:
            types["$nin"] = list(exclude_types)
        if types:
            q["type"] = types
        j = self.db["jobs"].find_one(q, {"params": 0, "logs": 0, "result": 0})
        if j:
            j["id"] = str(j.pop("_id"))
        return j

    def fail_orphaned_jobs(self):
        """Background threads do not survive an application process restart."""
        now = time.time()
        orphaned = list(self.db["jobs"].find({"status": "running"}, {"_id": 1, "stage": 1}))
        for job in orphaned:
            stage = job.get("stage") or "unknown"
            message = (
                "Generation worker stopped because the application restarted while "
                f"the job was at: {stage}. Retry the job to continue."
            )
            self.db["jobs"].update_one(
                {"_id": job["_id"], "status": "running"},
                {
                    "$set": {
                        "status": "failed",
                        "stage": "interrupted by application restart",
                        "error": message,
                        "updated_at": now,
                    },
                    "$push": {
                        "logs": {
                            "$each": [{
                                "stage": "interrupted by application restart",
                                "progress": None,
                                "at": now,
                            }],
                            "$slice": -80,
                        }
                    },
                },
            )
        if orphaned:
            log.warning("Marked %d orphaned running job(s) as failed.", len(orphaned))
        return len(orphaned)

    def sweep_stale_jobs(self, ttl_seconds=600):
        """Fail any 'running' job whose heartbeat (`updated_at`) is older than
        ttl_seconds. Workers call update_job_progress() regularly, so a stale
        updated_at means the worker thread is dead or hung. Runs on a timer,
        not just at startup, so live-process hangs also recover and the UI
        stops spinning forever.
        """
        now = time.time()
        cutoff = now - ttl_seconds
        stale = list(self.db["jobs"].find(
            {"status": "running", "updated_at": {"$lt": cutoff}},
            {"_id": 1, "stage": 1, "updated_at": 1}))
        for job in stale:
            stage = job.get("stage") or "unknown"
            idle = int(now - float(job.get("updated_at") or now))
            message = (
                f"Worker heartbeat lost — no progress for {idle}s while at: "
                f"{stage}. Marked failed by the stale-job sweeper. Retry to continue."
            )
            self.db["jobs"].update_one(
                {"_id": job["_id"], "status": "running"},
                {
                    "$set": {
                        "status": "failed",
                        "stage": "stalled",
                        "error": message,
                        "updated_at": now,
                    },
                    "$push": {
                        "logs": {
                            "$each": [{
                                "stage": "stalled — worker heartbeat lost",
                                "progress": None,
                                "at": now,
                            }],
                            "$slice": -80,
                        }
                    },
                },
            )
        if stale:
            log.warning("Swept %d stalled running job(s).", len(stale))
        return len(stale)
