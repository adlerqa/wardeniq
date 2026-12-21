"""The one-click demo project (app/demo_project.py, POST /api/demo-project).

The data checks run everywhere. The store checks need a real MongoDB and are marked
dbintegration, like tests/test_db_integration.py.
"""
import hashlib
import os
import uuid
from pathlib import Path

import pytest
from pymongo import MongoClient

import demo_project
from store import Store
from testgen.lineage import generate_test_identity_hash

ROOT = Path(__file__).resolve().parents[1]
TYPES = {"functional", "api", "ui", "e2e", "nfr"}
CATEGORY = {"api": "api_tests", "ui": "ui_validations", "e2e": "e2e_tests",
            "functional": "business_tests", "nfr": "edge_cases"}


def test_bundled_prd_matches_the_examples_copy():
    # The Docker image only ships app/, so the demo keeps its own copy of the PRD.
    # It must stay identical to the one the README points at.
    assert demo_project.PRD_FILE.read_text() == (ROOT / "examples" / "sample-prd.md").read_text()


def test_every_case_has_a_known_type_and_steps():
    data = demo_project.load_demo_data()
    assert data["cases"]
    for case in data["cases"]:
        assert case["type"] in TYPES, case["title"]
        assert case["steps"], case["title"]
        for step in case["steps"]:
            assert step["action"] and step["expected"], case["title"]


def test_cases_have_distinct_identities_once_type_is_removed():
    # create_demo_project pops `type` before saving; with it left in, the identity
    # hash reads it as a UI validation type and many cases would collapse into one.
    data = demo_project.load_demo_data()
    hashes = set()
    for case in data["cases"]:
        case = dict(case)
        test_type = case.pop("type")
        hashes.add(generate_test_identity_hash({**case, "category": CATEGORY[test_type]}))
    assert len(hashes) == len(data["cases"])


# ------------------------------------------------------------------ real MongoDB
MONGO_TEST_URI = os.getenv("MONGO_TEST_URI", "mongodb://localhost:27017")


class HashEmbedder:
    """Different texts get unrelated vectors, so no demo case looks like a copy of another."""

    dim = 8

    def __init__(self, fail=False):
        self.fail = fail

    def embed(self, text, task="document"):
        if self.fail:
            raise RuntimeError("model not pulled")
        digest = hashlib.sha256((text or "").encode()).digest()
        return [(b - 127.5) / 127.5 for b in digest[: self.dim]]


@pytest.fixture()
def store():
    try:
        probe = MongoClient(MONGO_TEST_URI, serverSelectionTimeoutMS=1500)
        probe.admin.command("ping")
        probe.close()
    except Exception:  # noqa: BLE001
        pytest.skip(f"no MongoDB reachable at {MONGO_TEST_URI!r}")
    db_name = f"wardeniq_test_{uuid.uuid4().hex[:10]}"
    s = Store(MONGO_TEST_URI, db_name, dim=8)
    try:
        s.ensure_indexes()
    except Exception:  # noqa: BLE001 -- no mongot on a plain mongod, as in test_db_integration
        pass
    try:
        yield s
    finally:
        s.client.drop_database(db_name)
        s.client.close()


@pytest.mark.dbintegration
def test_demo_project_is_created_once(store):
    expected = len(demo_project.load_demo_data()["cases"])
    first = demo_project.create_demo_project(store, HashEmbedder())
    assert first["created"] is True
    assert first["cases"] == expected

    project = store.get_project(first["project_id"])
    assert project["demo"] is True
    cases = store.get_feature_cases(first["feature_id"])
    assert len(cases) == expected
    assert all("demo" in (c.get("tags") or []) for c in cases)

    again = demo_project.create_demo_project(store, HashEmbedder())
    assert again == {"project_id": first["project_id"], "created": False}
    assert len([p for p in store.list_projects() if p.get("demo")]) == 1


@pytest.mark.dbintegration
def test_missing_embedding_model_writes_nothing(store):
    with pytest.raises(demo_project.DemoEmbeddingUnavailable):
        demo_project.create_demo_project(store, HashEmbedder(fail=True))
    assert store.list_projects() == []


@pytest.mark.dbintegration
def test_demo_project_can_be_deleted(store):
    made = demo_project.create_demo_project(store, HashEmbedder())
    store.delete_project(made["project_id"])
    assert store.list_projects() == []
    assert store.cases.count_documents({}) == 0
