"""Feature tiles show each feature's code and automation coverage without opening it."""
import api.routes.code_coverage as cc


class _Req:
    class state:  # noqa: N801
        user = None


class FakeStore:
    def list_features(self, pid):
        return [{"id": "f1", "version": 1, "ready_threshold": 30},
                {"id": "f2", "version": 2}, {"id": "bad", "version": 1}]

    def feature_coverage_report(self, fid):
        if fid == "bad":
            raise RuntimeError("broken")
        return {"f1": {"total_test_cases": 56, "coverage_pct": 30.4, "covered": 17, "partial": 39},
                "f2": {"total_test_cases": 0, "coverage_pct": 0}}[fid]

    def get_automation_coverage(self, fid, version=None):
        return {"coverage_pct": 76.8, "covered_count": 43} if fid == "f1" else None

    def feature_running_jobs(self, fid, pid):
        return [{"id": "j"}] if fid == "f2" else []


def test_each_feature_gets_code_and_automation_coverage(monkeypatch):
    monkeypatch.setattr(cc, "store", FakeStore())
    monkeypatch.setattr(cc, "_require_project", lambda request, pid: None)
    out = cc.project_feature_coverage("p1", _Req())["features"]
    assert [f["feature_id"] for f in out] == ["f1", "f2"]      # a broken feature is skipped
    f1 = out[0]
    assert (f1["code_pct"], f1["covered"], f1["automation_pct"], f1["automated"]) == (30.4, 17, 76.8, 43)
    assert f1["ready"] is True and f1["running"] is False      # 30.4 >= its 30% target
    assert out[1]["total"] == 0 and out[1]["running"] is True and out[1]["ready"] is False
