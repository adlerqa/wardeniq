"""Cross-project dashboard aggregation: active feature/case sets (latest version
per group) and the rollup counts/coverage the dashboard UI reads.

Moved out of store.py (Phase 5 of docs/dev/REFACTOR_PLAN.md). `active_feature_ids` /
`active_case_ids` / `counts` are named generically but live here (not
projects.py or steps_test_cases.py) because their only callers are
`dashboard()` and each other — this keeps that call graph in one file.
"""

from bson import ObjectId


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


class DashboardMixin(_Base):
    """No __init__: shares the collection attributes/state that store/base.py's
    BaseStore.__init__ sets up (composed last in store/__init__.py's Store MRO)."""

    def active_feature_ids(self, project_id=None):
        """Latest version per feature group → (set of active feature ids, set of group ids)."""
        q = {"project_id": project_id} if project_id else {}
        latest = {}
        for f in self.features.find(q, {"group_id": 1, "version": 1}):
            g = f.get("group_id", str(f["_id"]))
            v = f.get("version", 1)
            if g not in latest or v > latest[g][1]:
                latest[g] = (str(f["_id"]), v)
        return {x[0] for x in latest.values()}, set(latest.keys())

    def active_case_ids(self, active_fids):
        ids = set()
        for fid in active_fids:
            ids.update(self.feature_test_case_ids(fid))
        return ids

    def counts(self):
        active_fids, groups = self.active_feature_ids()
        return {"features": len(groups),
                "feature_versions": self.features.count_documents({}),
                "test_cases": len(self.active_case_ids(active_fids)),
                "total_cases_all_versions": self.cases.count_documents({}),
                "test_steps": self.steps.count_documents({}),
                "associations": self.assoc.count_documents({})}

    def documents_count(self):
        n = 0
        for f in self.features.find({}, {"sources": 1, "source": 1}):
            if f.get("sources"):
                n += len(f["sources"])
            elif f.get("source"):
                n += 1
        return n

    def _covered_and_dev_sets(self):
        """`dev` (the "automated" set) has two independent sources, and a case only
        needs ONE of them to count (issue #99): `by_dev_test` from PR-coverage
        analysis (self.coverage / pr_coverage — a developer-written test noticed
        while reviewing a PR's diff), and a match recorded by the automation
        scan (self.automation_coverage — a connected test repo's automated test
        matched to a generated case, app/workers/repo_scan_worker.py). These are
        genuinely different discovery mechanisms for the same question ("is
        there an automated test for this case"), and a project can have real,
        matched automation coverage with zero PR-coverage runs ever having
        happened — before this fix, that combination silently reported 0%
        automation on the Dashboard while the feature-level Automation Test
        Coverage panel (which already reads self.automation_coverage directly,
        see get_automation_coverage() in store/code_coverage.py) showed the
        real, non-zero count.
        """
        covered, _partial, dev = self._coverage_sets()
        return covered, dev

    def _coverage_sets(self):
        """(covered, partial_only, dev). Only a "covered" PR verdict counts as covered;
        a "partial" one (PR touched relevant code, implementation not confirmed) is kept
        apart and never lifts the headline % (issue #249). Entries stored before `status`
        existed were all full coverage."""
        covered, partial, dev = set(), set(), set()
        for c in self.coverage.find({}):
            for x in c.get("covered", []):
                tcid = x.get("test_case_id")
                if x.get("status", "covered") == "covered":
                    covered.add(tcid)
                else:
                    partial.add(tcid)
                if x.get("by_dev_test"):
                    dev.add(tcid)
        # The same sources the feature page counts, so the Dashboard and a feature's own
        # coverage card agree: branches named after the Jira ticket (and the ticket's
        # merged commits on main), and the Mind Map's review of the code on main.
        branch_cov = getattr(self, "branch_cov", None)
        code_cov = getattr(self, "code_cov", None)
        for b in (branch_cov.find({}, {"covered": 1}) if branch_cov is not None else []):
            for x in b.get("covered") or []:
                tcid = x.get("test_case_id")
                if x.get("status", "covered") == "covered":
                    covered.add(tcid)
                else:
                    partial.add(tcid)
                if x.get("by_dev_test"):
                    dev.add(tcid)
        for doc in (code_cov.find({}, {"result.cases": 1}) if code_cov is not None else []):
            for x in (doc.get("result") or {}).get("cases") or []:
                if x.get("status") == "covered":
                    covered.add(x.get("test_case_id"))
                elif x.get("status") == "partial":
                    partial.add(x.get("test_case_id"))
        for doc in self.automation_coverage.find({}, {"items": 1}):
            for item in doc.get("items", []):
                if item.get("status") == "covered" and item.get("generated_id"):
                    dev.add(item["generated_id"])
        return covered, partial - covered, dev

    def _active_for_projects(self, project_ids):
        """active_feature_ids() restricted to a set of projects."""
        fids, groups = set(), set()
        for pid in sorted(project_ids):
            f, g = self.active_feature_ids(pid)
            fids |= f
            groups |= g
        return fids, groups

    def _feature_rollup(self, fids):
        """The two numbers each feature tile shows, for every active feature that has test
        cases: code coverage from feature_coverage_report() (PRs, ticket branches, main
        commits and the Mind Map) and automation from the feature's current automation
        snapshot. The Dashboard and per-project figures are averages of these, so they
        always agree with what the features themselves show."""
        ids = [i for i in fids if ObjectId.is_valid(i)]
        versions = {str(f["_id"]): f.get("version", 1)
                    for f in self.features.find({"_id": {"$in": [ObjectId(i) for i in ids]}},
                                                {"version": 1, "project_id": 1})}
        rows = []
        for fid in sorted(ids):
            rep = self.feature_coverage_report(fid)
            total = rep.get("total_test_cases", 0) or 0
            if not total:
                continue
            snap = self.get_automation_coverage(fid, version=versions.get(fid, 1)) or {}
            items = snap.get("items") or []
            automated = snap.get("covered_count")
            if automated is None:
                automated = sum(1 for i in items if i.get("status") == "covered")
            auto_pct = snap.get("coverage_pct")
            if auto_pct is None:
                auto_pct = round(100 * automated / len(items), 1) if items else 0
            rows.append({"feature_id": fid, "total": total,
                         "code_pct": rep.get("coverage_pct", 0) or 0,
                         "covered": rep.get("covered", 0) or 0,
                         "partial": rep.get("partial", 0) or 0,
                         "automation_pct": auto_pct or 0,
                         "automated": automated or 0})
        return rows

    @staticmethod
    def _average(rows, key):
        return round(sum(r[key] for r in rows) / len(rows), 1) if rows else 0

    def dashboard(self, project_ids=None):
        """Global rollup; with `project_ids` (a user limited to some projects) every
        count and the per-project list only reflect those projects."""
        scoped = project_ids is not None
        pids = sorted(project_ids or [])
        if scoped:
            active_fids, groups = self._active_for_projects(pids)
        else:
            active_fids, groups = self.active_feature_ids()
        active = self.active_case_ids(active_fids)
        total_cases = len(active)
        by_type = {t: 0 for t in ["functional", "e2e", "api", "ui", "nfr"]}
        if active:
            for c in self.cases.find({"_id": {"$in": [ObjectId(i) for i in active]}}, {"type": 1}):
                if c.get("type") in by_type:
                    by_type[c["type"]] += 1
        rollup = self._feature_rollup(active_fids)
        docs = 0
        for f in self.features.find({"_id": {"$in": [ObjectId(i) for i in active_fids]}},
                                    {"sources": 1, "source": 1}):
            docs += len(f.get("sources") or ([f["source"]] if f.get("source") else []))
        # per-project rollup (active only)
        projects = []
        pq = {"_id": {"$in": [ObjectId(x) for x in pids if ObjectId.is_valid(x)]}} if scoped else {}
        for p in self.projects.find(pq):
            pid = str(p["_id"])
            afids, pgroups = self.active_feature_ids(pid)
            pcases = self.active_case_ids(afids)
            tc = len(pcases)
            prows = [r for r in rollup if r["feature_id"] in afids]
            projects.append({
                "id": pid, "name": p.get("name"), "features": len(pgroups), "test_cases": tc,
                "code_pct": self._average(prows, "code_pct"),
                "automation_pct": self._average(prows, "automation_pct"),
                "prs": self.prs.count_documents({"project_id": pid}),
                "repos": self.repos.count_documents({"project_id": pid})})
        by_pid = {"project_id": {"$in": pids}} if scoped else {}
        if scoped:
            step_ids = set()
            if active:
                for c in self.cases.find({"_id": {"$in": [ObjectId(i) for i in active]}},
                                         {"step_ids": 1}):
                    step_ids.update(c.get("step_ids") or [])
            n_steps = len(step_ids)
        else:
            n_steps = self.steps.count_documents({})
        return {
            "counts": {
                "projects": self.projects.count_documents(pq),
                "features": len(groups),
                "feature_versions": self.features.count_documents(by_pid),
                "test_cases": total_cases,
                "test_steps": n_steps,
                "documents": docs,
                "repos": self.repos.count_documents(by_pid),
                "pull_requests": self.prs.count_documents(by_pid),
            },
            # Averages of the per-feature figures (see _feature_rollup), so the headline
            # matches the feature tiles. The counts are sums over the same features.
            "coverage": {
                "code_pct": self._average(rollup, "code_pct"),
                "automation_pct": self._average(rollup, "automation_pct"),
                "covered_cases": sum(r["covered"] for r in rollup),
                "automated_cases": sum(r["automated"] for r in rollup),
                "partial_cases": sum(r["partial"] for r in rollup),
                "features_averaged": len(rollup),
            },
            "by_type": by_type,
            "projects": projects,
        }
