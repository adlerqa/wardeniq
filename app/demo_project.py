"""One-click demo project: the sample password-reset PRD plus a ready-made test suite.

A first run of wardenIQ needs a generation model, and a small local model can take a long
time to write a suite. The demo lets a new user see projects, features, test cases and
steps straight away. Its cases were written ahead of time from ``demo/sample-prd.md``
(the same file as ``examples/sample-prd.md``) and are saved through the same
``_persist_case`` path generation uses, so they look and behave like generated ones.
Only the embedding model is needed, and the default install downloads it first.

The project is marked ``demo: True`` so loading it twice returns the existing one.
"""
import json
from pathlib import Path

from extract import chunk as chunk_doc
from testgen.service import _persist_case

DEMO_DIR = Path(__file__).resolve().parent / "demo"
PRD_FILE = DEMO_DIR / "sample-prd.md"
CASES_FILE = DEMO_DIR / "password_reset_cases.json"


class DemoEmbeddingUnavailable(RuntimeError):
    """The embedding model did not answer, so the demo cannot be saved yet."""


def load_demo_data() -> dict:
    data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    data["prd_text"] = PRD_FILE.read_text(encoding="utf-8")
    return data


def find_demo_project(store):
    for p in store.list_projects():
        if p.get("demo"):
            return p
    return None


def create_demo_project(store, embedder) -> dict:
    """Create the demo project, or return the one that exists. Raises
    DemoEmbeddingUnavailable before writing anything if the embedder is not ready."""
    existing = find_demo_project(store)
    if existing:
        return {"project_id": existing["id"], "created": False}

    data = load_demo_data()
    # Probe first: a missing embedding model is the likely failure on a fresh install
    # (the model is still downloading), and it should not leave half a project behind.
    try:
        embedder.embed("wardenIQ demo project")
    except Exception as exc:  # noqa: BLE001
        raise DemoEmbeddingUnavailable(
            "The embedding model is not answering yet, so the demo project cannot be "
            "loaded. On a first launch it may still be downloading: try again in a few "
            "minutes, or check Configuration > Models."
        ) from exc

    meta = data["project"]
    pid = store.create_project(meta["name"], description=meta["description"])
    store.update_project(pid, {"demo": True})
    try:
        feat = data["feature"]
        source = feat["source"]
        raw = f"### Document: {source}\n{data['prd_text']}"
        fid = store.create_feature(feat["name"], pid, [source], raw, feat["summary"],
                                   embedder.embed(raw[:2000]))
        chunks = [{"source": source, "chunk_index": i, "text": ch,
                   "embedding": embedder.embed(ch)}
                  for i, ch in enumerate(chunk_doc(raw, max_chars=1200, overlap=150))]
        store.add_feature_chunks(fid, pid, chunks)
        case_ids = []
        for case in data["cases"]:
            case = dict(case)
            # `type` picks the test type here; left in the dict, the identity hash
            # would read it as a UI validation type and treat the cases as duplicates.
            test_type = case.pop("type")
            cid, _reused, _, _ = _persist_case(store, embedder, fid, pid, case, test_type,
                                               origin="demo")
            case_ids.append(cid)
    except Exception:
        store.delete_project(pid)
        raise
    return {"project_id": pid, "feature_id": fid, "created": True,
            "cases": len(set(case_ids))}
