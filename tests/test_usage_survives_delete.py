"""Deleting a project or feature must not erase the token usage its jobs spent.

Jobs that recorded usage (or are still running) are archived instead of deleted,
so Usage & Cost keeps counting them under "<name> (deleted)".
"""

import os
import uuid

import pytest
from pymongo import MongoClient

from store import Store

MONGO_TEST_URI = os.getenv("MONGO_TEST_URI", "mongodb://localhost:27017")

USAGE = {
    "prompt_tokens": 1_000_000, "completion_tokens": 100_000, "total_tokens": 1_100_000,
    "by_model": {"claude-opus-5-5": {"calls": 3, "prompt_tokens": 1_000_000,
                                     "completion_tokens": 100_000, "kind": "llm"}},
}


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


def _project(store, name):
    return str(store.projects.insert_one({"name": name}).inserted_id)


def _feature(store, pid, name):
    return str(store.features.insert_one({"project_id": pid, "name": name}).inserted_id)


def _job(store, pid, fid=None, usage=None, status="done"):
    jid = store.create_job("generate", {"text": "big params"}, project_id=pid, feature_id=fid)
    store.db["jobs"].update_one({"_id": __import__("bson").ObjectId(jid)},
                                {"$set": {"status": status}})
    if usage:
        store.set_job_usage(jid, usage)
    return jid


@pytest.mark.dbintegration
def test_project_delete_keeps_usage(store):
    pid = _project(store, "Flynt App")
    fid = _feature(store, pid, "Lead agents")
    spent = _job(store, pid, fid, usage=USAGE)
    _job(store, pid, fid)                       # no usage: removed
    _job(store, pid, usage=USAGE)               # project-level job with usage
    before = store.usage_summary()["totals"]

    store.delete_project(pid)

    after = store.usage_summary()
    assert after["totals"] == before
    assert after["totals"]["cost_usd"] == pytest.approx(2 * (4 + 2.0))
    assert [p["name"] for p in after["by_project"]] == ["Flynt App (deleted)"]
    assert {r["feature_name"] for r in after["recent"]} == {"Lead agents (deleted)", ""}
    assert store.db["jobs"].count_documents({}) == 2
    kept = store.get_job(spent)
    assert kept["archived"] is True and "params" not in kept
    assert store.list_jobs() == []


@pytest.mark.dbintegration
def test_feature_delete_keeps_usage_and_running_jobs(store):
    pid = _project(store, "Flynt App")
    fid = _feature(store, pid, "Lead agents")
    _job(store, pid, fid, usage=USAGE)
    running = _job(store, pid, fid, status="running")
    _job(store, pid, fid)

    store.delete_feature(fid)

    assert store.db["jobs"].count_documents({}) == 2
    # A running job saves its usage when it finishes; that must still land.
    store.set_job_usage(running, USAGE)
    totals = store.usage_summary()["totals"]
    assert totals["total_tokens"] == 2 * USAGE["total_tokens"]
    assert store.usage_summary()["by_project"][0]["name"] == "Flynt App"
