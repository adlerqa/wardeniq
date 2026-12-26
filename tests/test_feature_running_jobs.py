"""The feature page shows that analysis is still running until its jobs end."""

import os
import time
import uuid

import pytest
from bson import ObjectId
from pymongo import MongoClient

from store import Store

MONGO_TEST_URI = os.getenv("MONGO_TEST_URI", "mongodb://localhost:27017")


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
        yield s
    finally:
        s.client.drop_database(db_name)
        s.client.close()


def _set(store, jid, **fields):
    store.db["jobs"].update_one({"_id": ObjectId(jid)}, {"$set": fields})


@pytest.mark.dbintegration
def test_running_jobs_for_a_feature(store):
    pid, other_pid = "p1", "p2"
    gen = store.create_job("generate", {}, "Generate", pid, "f1")
    branches = store.create_job("ticket_branches", {}, "Ticket branches — FD-870", pid, "f1")
    mind_map = store.create_job("codeanalysis", {}, "Mind Map", pid, None)
    store.create_job("generate", {}, "Other feature", pid, "f2")          # another feature
    store.create_job("codeanalysis", {}, "Other project", other_pid, None)
    store.create_job("test_import", {}, "Import", pid, None)              # not coverage
    store.create_job("codeanalysis", {}, "Mind Map · other", pid, "f2")   # run for another feature
    done = store.create_job("pr_coverage", {}, "Done", pid, "f1")
    _set(store, done, status="succeeded")
    stale = store.create_job("pr_coverage", {}, "Stale", pid, "f1")
    _set(store, stale, updated_at=time.time() - 3600)

    jobs = store.feature_running_jobs("f1", pid)

    assert [j["id"] for j in jobs] == [gen, branches, mind_map]
    assert [j["this_feature"] for j in jobs] == [True, True, False]
    assert jobs[1]["label"] == "Ticket branches — FD-870"

    _set(store, gen, status="succeeded")
    _set(store, branches, status="failed")
    _set(store, mind_map, status="succeeded")
    assert store.feature_running_jobs("f1", pid) == []
