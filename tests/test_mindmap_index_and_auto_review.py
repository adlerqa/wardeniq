"""The code index reads the whole repo, the model review is bounded, and new features
are reviewed against the saved index automatically."""
import io
import tarfile

import coverage as cov
import extract


def _tar(n):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for i in range(n):
            data = f"int f{i}() {{ return {i}; }}".encode()
            info = tarfile.TarInfo(f"o-r-sha/lib/f{i}.dart")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_the_index_is_no_longer_cut_off_at_400_files():
    files, stats = extract.source_files_from_tar(_tar(450), return_stats=True)
    assert len(files) == 450 and stats["capped_at"] is None
    files, stats = extract.source_files_from_tar(_tar(30), max_files=10, return_stats=True)
    assert len(files) == 10 and stats["capped_at"] == 10


def test_the_file_limit_is_part_of_the_index_fingerprint():
    assert cov.INDEX_RULES_FINGERPRINT.startswith("indexrules:")
    import hashlib
    base = "\n".join(cov._INDEX_RULE_PATTERNS).encode()
    assert cov.INDEX_RULES_FINGERPRINT != "indexrules:" + hashlib.sha256(base).hexdigest()[:16]


class _LLM:
    model = "claude-opus-5-5"
    provider = "anthropic"

    def __init__(self):
        self.calls = 0

    def chat_json(self, system, user, **kw):
        self.calls += 1
        return {"cases": []}


def test_the_review_reads_at_most_max_windows(monkeypatch):
    monkeypatch.setattr(cov, "excerpt_total_chars", lambda llm: 4000)
    cases = [{"id": f"c{i}", "title": f"case {i}", "type": "functional", "steps": []} for i in range(3)]
    code = [{"repo": "o/r", "path": f"lib/f{i}.dart", "text": "x" * 3000} for i in range(40)]
    llm = _LLM()
    cov.review_code_coverage(llm, "F", "req", cases, code, max_windows=3)
    assert llm.calls == 3
    llm = _LLM()
    cov.review_code_coverage(llm, "F", "req", cases, code, max_windows=0)
    assert llm.calls > 3


def test_a_new_feature_is_reviewed_once_the_code_is_indexed(monkeypatch):
    from workers import generation as g
    launched = []
    monkeypatch.setattr(g, "launch_job", lambda jtype, params, **kw: launched.append((jtype, params, kw)) or "j1")
    monkeypatch.setattr(g.store, "get_feature", lambda fid: {"id": fid, "name": "Import Leads", "project_id": "p1"})
    monkeypatch.setattr(g.store, "feature_test_case_ids", lambda fid: ["c1"])
    monkeypatch.setattr(g.store, "feature_running_jobs", lambda fid, pid=None: [])
    import core.deps as deps
    monkeypatch.setattr(deps, "_implementation_repo_docs", lambda pid: [{"_id": "r1"}])
    monkeypatch.setattr(g.store, "get_code_index", lambda rid: None)
    assert g._auto_review_new_feature("f1") is None and launched == []      # never indexed
    monkeypatch.setattr(g.store, "get_code_index", lambda rid: {"count": 10})
    assert g._auto_review_new_feature("f1") == "j1"
    jtype, params, kw = launched[0]
    assert jtype == "codeanalysis" and params["feature_ids"] == ["f1"]
    assert params["max_windows"] == g.AUTO_REVIEW_MAX_WINDOWS and not params["index_only"]
    monkeypatch.setattr(g, "AUTO_REVIEW", False)
    assert g._auto_review_new_feature("f1") is None
