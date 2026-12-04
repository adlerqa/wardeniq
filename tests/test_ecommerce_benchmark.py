"""Tests for the e-commerce model benchmark: the four documents and their labels, the
multi-document ingest, the new metrics, and the PR gap-analysis fixtures and runner.

Nothing here needs a model, Ollama or MongoDB. The labels are checked against the documents
themselves, so a reviewer who edits a document or a label gets a failing test until the two
agree again; the runner records the hashes of both in every result.
"""
import importlib.util
import re
import types
from pathlib import Path

import pytest

import grounding
import hunk_evidence
from tests.eval import ecommerce_fixture as fx
from tests.eval import ecommerce_pr_fixtures as prfx
from tests.eval import generation_metrics as m

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen_runner = _load("eval_generation_runner_ecom", "scripts/eval_generation.py")
pr_runner = _load("eval_pr_coverage_runner", "scripts/eval_pr_coverage.py")


@pytest.fixture(autouse=True)
def _other_test_modules_may_have_imported_the_app(monkeypatch):
    monkeypatch.setattr(gen_runner, "LIVE_STATE_MODULES", ())
    # the PR runner imports eval_generation under its own name, so it has its own copy
    monkeypatch.setattr(pr_runner.base, "LIVE_STATE_MODULES", ())


def doc(name):
    return (ROOT / fx.CORPUS_DIR / name).read_text(encoding="utf-8")


# =========================================================================== the corpus
class TestCorpusAndLabels:
    def test_there_are_four_documents_and_they_exist(self):
        assert len(fx.DOCUMENTS) == 4
        for name in fx.DOCUMENTS:
            assert (ROOT / fx.CORPUS_DIR / name).is_file(), name

    def test_the_documents_are_long_enough_to_be_a_real_feature_specification(self):
        """The benchmark is meant to look like a real specification set, not a toy: a few
        thousand words per document, more than 15,000 in all. A shorter corpus would not show
        how a model copes with finding rules in long text."""
        words = {name: len(doc(name).split()) for name in fx.DOCUMENTS}
        for name, count in words.items():
            assert count >= 3000, f"{name} has only {count} words"
        assert sum(words.values()) >= 15000, words

    def test_there_are_many_labels_across_all_four_documents(self):
        assert len(fx.REQUIREMENTS) >= 150
        per_doc = {name: sum(1 for r in fx.REQUIREMENTS if r["source"] == name)
                   for name in fx.DOCUMENTS}
        assert all(count >= 25 for count in per_doc.values()), per_doc

    def test_every_label_excerpt_is_verbatim_in_its_source_document(self):
        for req in fx.REQUIREMENTS:
            assert req["source"] in fx.DOCUMENTS, req["id"]
            assert req["excerpt"] in doc(req["source"]), f"{req['id']}: excerpt not in {req['source']}"

    def test_ids_are_unique_and_every_document_has_labels(self):
        ids = [r["id"] for r in fx.REQUIREMENTS]
        assert len(ids) == len(set(ids))
        assert {r["source"] for r in fx.REQUIREMENTS} == set(fx.DOCUMENTS)

    def test_labels_are_well_formed(self):
        out = m.requirement_coverage(fx.REQUIREMENTS, ["nothing relevant"])
        assert out["invalid_requirements"] == 0
        assert out["total"] == len(fx.REQUIREMENTS)
        for req in fx.REQUIREMENTS:
            for group in req["must_mention"]:
                for phrase in group:
                    assert phrase == phrase.lower(), f"{req['id']}: {phrase!r} must be lower case"

    def test_a_label_covers_the_sentence_it_was_taken_from(self):
        """A label that cannot match its own source sentence can never be satisfied by a case
        that quotes the document, so it would silently lower every model's coverage."""
        for req in fx.REQUIREMENTS:
            out = m.requirement_coverage([req], [req["excerpt"].lower()])
            assert out["covered"] == 1, f"{req['id']} does not match its own excerpt"

    def test_each_replaced_rule_is_really_replaced_in_the_documents(self):
        """Every superseded rule must state the OLD value in the PRD and be REPLACED, in
        words, by a decision in the meeting notes. Without both, the trap labels nothing."""
        prd, notes = doc(fx.D1), doc(fx.D4)
        expected = {
            "STALE-HOLD": ("for 30 minutes", "30 minutes to 15 minutes", "replaces the 30 minutes"),
            "STALE-GUESTLINK": ("The link is valid for 24 hours.", "72 hours instead of 24 hours",
                                "replaces the 24 hours"),
            "STALE-SAVEDCARDS": ("save up to 5 cards", "up to 3 cards instead of 5",
                                 "replaces the 5 cards"),
        }
        assert {r["id"] for r in fx.SUPERSEDED} == set(expected)
        for rule in fx.SUPERSEDED:
            old_in_prd, decision, replaces = expected[rule["id"]]
            assert old_in_prd in prd, rule["id"]
            assert decision in notes and replaces in notes, rule["id"]
            assert rule["replaced_in"] == fx.D1 and rule["replaced_by"] == fx.D4

    def test_out_of_scope_topics_are_really_out_of_scope_in_the_documents(self):
        everything = " ".join(doc(n) for n in fx.DOCUMENTS).lower()
        for item in fx.OUT_OF_SCOPE:
            assert any(p in everything for p in item["phrases"]), \
                f"{item['id']} is not mentioned in any document, so it labels nothing"

    def test_the_api_spec_and_policy_never_state_the_replaced_values(self):
        """Only the PRD holds the old values (and the notes replace them). If the API spec or the
        policy repeated one, a model could not be blamed for either choice."""
        for name in (fx.D2, fx.D3):
            text = doc(name)
            assert not re.search(r"\b(30|15) minutes\b", text), name
            assert "24 hours" not in text.replace("remembered for 24 hours", "").replace(
                "24 hours without payment", "").replace("nobody paid for 24 hours", ""), name

    def test_hash_changes_when_a_label_or_trap_changes(self, monkeypatch):
        before = fx.fixture_hash()
        monkeypatch.setattr(fx, "REQUIREMENTS",
                            [dict(fx.REQUIREMENTS[0], must_mention=[["x"]])] + fx.REQUIREMENTS[1:])
        assert fx.fixture_hash() != before
        monkeypatch.undo()
        monkeypatch.setattr(fx, "OUT_OF_SCOPE", fx.OUT_OF_SCOPE[:-1])
        assert fx.fixture_hash() != before


# =========================================================================== metrics
class TestMultiDocumentMetrics:
    def test_coverage_by_source_groups_requirements_by_document(self):
        reqs = [{"id": "A", "source": "d1.md", "must_mention": [["x"]]},
                {"id": "B", "source": "d1.md", "must_mention": [["y"]]},
                {"id": "C", "source": "d2.md", "must_mention": [["z"]]}]
        cov = m.requirement_coverage(reqs, ["x here", "z here"])
        groups = m.coverage_by_source(reqs, cov)
        assert groups["d1.md"] == {"total": 2, "covered": 1, "rate": 0.5}
        assert groups["d2.md"] == {"total": 1, "covered": 1, "rate": 1.0}

    def test_superseded_rule_needs_both_the_old_value_and_the_topic(self):
        rule = fx.SUPERSEDED
        hit = m.trap_hits(["the stock hold lasts 30 minutes then expires"], rule, [])
        assert hit["superseded_rule"]["cases"] == 1
        # 30 minutes about something else (the old rule's number, a different topic)
        miss = m.trap_hits(["the confirmation email arrives within 30 minutes"], rule, [])
        assert miss["superseded_rule"]["cases"] == 0
        # the current rule is not a hit
        ok = m.trap_hits(["the stock hold lasts 15 minutes"], rule, [])
        assert ok["superseded_rule"]["cases"] == 0

    def test_out_of_scope_counts_cases_per_topic(self):
        texts = ["add the item to the wishlist", "pay with apple pay", "pay by card"]
        hit = m.trap_hits(texts, [], fx.OUT_OF_SCOPE)
        assert hit["out_of_scope"]["cases"] == 2
        assert hit["out_of_scope"]["by_topic"]["OOS-WISHLIST"] == 1
        assert hit["out_of_scope"]["by_topic"]["OOS-APPLEPAY"] == 1
        assert hit["method"] == "keyword-heuristic"

    def test_duplicate_titles_ignore_case_and_punctuation(self):
        out = m.duplicate_titles(["Apply a coupon", "apply a coupon!", "Cancel an order", ""])
        assert out == {"cases": 3, "duplicate_titles": 1}

    def test_flatten_run_adds_the_new_numbers_only_when_they_were_recorded(self):
        old = m.flatten_run({"requirement_coverage": {"rate": 0.5}})
        assert not any(k.startswith("coverage_") or k in ("superseded_rule_cases",
                                                          "out_of_scope_cases",
                                                          "duplicate_titles") for k in old)
        new = m.flatten_run({
            "requirement_coverage": {"rate": 0.5},
            "coverage_by_source": {"01-checkout-payment-prd.md": {"rate": 0.75}},
            "traps": {"superseded_rule": {"cases": 2}, "out_of_scope": {"cases": 1}},
            "duplicates": {"duplicate_titles": 3}})
        assert new["coverage_01_checkout_payment_prd_md"] == 0.75
        assert new["superseded_rule_cases"] == 2 and new["out_of_scope_cases"] == 1
        assert new["duplicate_titles"] == 3


# =========================================================================== ingest and run
class FakeStore:
    instances = []

    def __init__(self, uri, db_name, dim=8):
        self.db = types.SimpleNamespace(name=db_name)
        self.client = types.SimpleNamespace(drop_database=lambda name: None,
                                            list_database_names=lambda: [db_name])
        self.cases = [{"type": "api", "title": "Refuse a second coupon", "priority": "P1",
                       "preconditions": ["a coupon is applied"],
                       "steps": [{"action": "apply another code", "expected": "409"}]}]
        self.created = []
        FakeStore.instances.append(self)

    def create_project(self, name):
        return "p1"

    def create_feature(self, name, project_id, sources, text, summary, embedding):
        self.created.append({"name": name, "sources": sources, "text": text, "summary": summary})
        return "f1"

    def add_feature_chunks(self, fid, pid, chunks):
        self.chunks = chunks

    def get_feature_cases(self, fid):
        return self.cases

    def search_degraded(self):
        return {}


class FakeEmbedder:
    def embed(self, text, task="document"):
        return [0.0] * 8


class StubLLM:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []

    def chat_json(self, system, user, **kw):
        self.calls.append({"label": "other", "outcome": "ok", "seconds": 0.5,
                           "prompt_chars": 10, "response_chars": 5})
        return {"summary": "Customers pay for a filled cart and can later cancel or return the order."}


def documents():
    return [(name, doc(name)) for name in fx.DOCUMENTS]


class TestMultiDocumentIngest:
    def test_the_four_documents_become_one_feature_like_the_app_does_it(self):
        store = FakeStore("mongodb://x", "wardeniq_eval_t")
        fid, summary, source, n_chunks = gen_runner.ingest_documents(
            store, FakeEmbedder(), StubLLM(), "p1", fx.FEATURE_NAME, documents())
        assert fid == "f1" and source == "model" and n_chunks == len(store.chunks) > 4
        made = store.created[0]
        assert made["sources"] == fx.DOCUMENTS
        for name in fx.DOCUMENTS:
            assert f"### Document: {name}\n" in made["text"]
        # the sections are in upload order and separated by a blank line, as in the route
        positions = [made["text"].index(f"### Document: {n}") for n in fx.DOCUMENTS]
        assert positions == sorted(positions)
        assert "\n\n### Document: " + fx.DOCUMENTS[1] in made["text"]
        # the app labels every chunk with the first document's name
        assert {c["source"] for c in store.chunks} == {fx.DOCUMENTS[0]}

    def test_an_empty_document_is_skipped_not_listed(self):
        store = FakeStore("mongodb://x", "wardeniq_eval_t")
        gen_runner.ingest_documents(store, FakeEmbedder(), StubLLM(), "p1", "F",
                                    [("a.md", "text a"), ("empty.md", "   \n")])
        assert store.created[0]["sources"] == ["a.md"]

    def test_run_repeat_takes_a_document_list_and_records_the_new_measurements(self):
        cfg = gen_runner.EvalConfig(model="stub", mongo_uri="mongodb://127.0.0.1:1/?x=1",
                                    corpus="ecommerce", total=fx.DEFAULT_TOTAL)
        made = []

        def factory(name):
            store = FakeStore(cfg.mongo_uri, name)
            store.cases = cases
            made.append(store)
            return store

        cases = [
            {"type": "functional", "title": "Second coupon is refused", "priority": "P1",
             "preconditions": [], "steps": [{"action": "apply another code on a cart with one coupon",
                                             "expected": "refused"}]},
            {"type": "functional", "title": "Second coupon is refused", "priority": "P1",
             "preconditions": [], "steps": [{"action": "stock hold lasts 30 minutes", "expected": "x"}]},
            {"type": "functional", "title": "Add to wishlist", "priority": "P3",
             "preconditions": [], "steps": [{"action": "open the wishlist", "expected": "x"}]}]

        def pipeline(**kwargs):
            kwargs["update_job_fn"]("Persisting", 90)
            return {"cases_new": 3, "errors": [],
                    "testgen_filter": {"generated": 3, "persisted": 3, "rejected": 0,
                                       "rejected_by_reason": {}}}

        run = gen_runner.run_repeat(cfg, 1, documents(), store_factory=factory,
                                    llm_factory=StubLLM, embedder=FakeEmbedder(),
                                    pipeline_fn=pipeline)
        assert run["ok"] is True, run.get("error")
        store = made[0]
        assert run["ingest"]["chunks"] == len(store.chunks)
        assert store.created[0]["name"] == fx.FEATURE_NAME
        assert set(run["coverage_by_source"]) == set(fx.DOCUMENTS)
        assert run["requirement_coverage"]["total"] == len(fx.REQUIREMENTS)
        assert run["traps"]["superseded_rule"]["cases"] == 1
        assert run["traps"]["out_of_scope"]["by_topic"]["OOS-WISHLIST"] == 1
        assert run["duplicates"]["duplicate_titles"] == 1
        # the full cases are kept, not only the titles
        assert run["case_details"][0]["steps"][0]["expected"] == "refused"
        assert run["persisted_cases"][0] == {"type": "functional",
                                             "title": "Second coupon is refused"}

    def test_one_document_corpus_is_unchanged(self):
        cfg = gen_runner.EvalConfig(model="stub", mongo_uri="mongodb://127.0.0.1:1/?x=1")
        assert cfg.corpus == "password-reset" and cfg.capture_replies is False
        assert cfg.fixture is gen_runner.fixture

    def test_total_defaults_follow_the_corpus(self):
        args = gen_runner.parse_args(["--model", "m", "--mongo-uri", "mongodb://x", "--corpus",
                                      "ecommerce"])
        assert args.total == fx.DEFAULT_TOTAL
        args = gen_runner.parse_args(["--model", "m", "--mongo-uri", "mongodb://x"])
        assert args.total == 16
        args = gen_runner.parse_args(["--model", "m", "--mongo-uri", "mongodb://x", "--corpus",
                                      "ecommerce", "--total", "20"])
        assert args.total == 20

    def test_meta_lists_every_document_with_its_hash(self):
        cfg = gen_runner.EvalConfig(model="stub", mongo_uri="mongodb://x", corpus="ecommerce")
        docs = [(n, (ROOT / fx.CORPUS_DIR / n).read_bytes()) for n in fx.DOCUMENTS]
        meta = gen_runner.corpus_meta(cfg, b"".join(b for _, b in docs), docs)
        assert [d["name"] for d in meta["documents"]] == fx.DOCUMENTS
        assert all(len(d["sha256"]) == 64 for d in meta["documents"])
        assert meta["feature_name"] == fx.FEATURE_NAME


class TestReplyCapture:
    def test_a_reply_is_kept_only_when_asked_for(self):
        for capture in (False, True):
            llm = gen_runner.RecordingLLM(provider="ollama", model="m",
                                          ollama_url="http://127.0.0.1:1", capture_replies=capture)
            llm.calls.append({"label": "x"})
            assert llm.capture_replies is capture


# =========================================================================== PR fixtures
class TestPrFixtures:
    def test_cases_and_answer_key_are_consistent(self):
        ids = prfx.case_ids()
        assert len(ids) == len(set(ids)) == 17
        for pr in prfx.PRS:
            assert set(pr["implemented"]) <= set(ids), pr["id"]
            assert pr["trap"]

    def test_the_code_that_proves_each_implemented_case_is_in_the_diff(self):
        for pr in prfx.PRS:
            text = "\n".join(h["code"] for h in hunk_evidence.split_hunks(pr["files"]))
            for cid, snippets in pr["implemented"].items():
                assert snippets, (pr["id"], cid)
                for snippet in snippets:
                    assert snippet in text, f"PR {pr['id']} {cid}: {snippet!r} not in the diff"

    def test_every_file_is_production_code_and_becomes_hunks(self):
        for pr in prfx.PRS:
            prod, tests, infra = grounding.classify_diff_files(pr["files"])
            assert len(prod) == len(pr["files"]) and not tests and not infra, pr["id"]
            assert hunk_evidence.split_hunks(pr["files"]), pr["id"]

    def test_each_trap_is_really_in_the_code(self):
        code = {pr["id"]: "\n".join(f["patch"] for f in pr["files"]) for pr in prfx.PRS}
        # A: nothing limits a percent coupon to 50%
        assert not re.search(r"(?<!\d)50(?!\d)", code["A"]) and "min(" in code["A"]
        # B: no delivered check and no refund
        assert "delivered_on is None" not in code["B"] and "order_not_delivered" not in code["B"]
        assert "refund" not in code["B"].lower()
        # C: no owner check
        assert "403" not in code["C"] and "forbidden" not in code["C"]
        # D: the hold is 30 minutes while the case says 15
        assert "HOLD_MINUTES = 30" in code["D"]
        case = {c["id"]: c for c in prfx.CASES}["GC-15"]
        assert "15 minutes" in case["title"]
        # E: the old route only
        assert "/api/v1/orders/" in code["E"] and "/api/v2/" not in code["E"]

    def test_the_old_route_is_a_different_endpoint_for_the_cancel_cases(self):
        pr = {p["id"]: p for p in prfx.PRS}["E"]
        endpoints = hunk_evidence.diff_endpoints(pr["files"])
        cases = {c["id"]: c for c in prfx.CASES}
        assert hunk_evidence.endpoint_status(cases["GC-07"], endpoints) == "conflict"
        assert hunk_evidence.endpoint_status(cases["GC-08"], endpoints) == "conflict"

    def test_hash_changes_with_the_diff_or_the_key(self, monkeypatch):
        before = prfx.fixture_hash()
        monkeypatch.setitem(prfx.PRS[0], "implemented", {})
        assert prfx.fixture_hash() != before


# =========================================================================== PR scoring
class TestScoring:
    PR = {"implemented": {"GC-02": ["coupon_minimum_not_met"], "GC-03": ["coupon_already_applied"]}}

    def test_precision_recall_false_claims_and_evidence(self):
        answers = [{"test_case_id": "GC-02", "status": "covered", "hunks": ["H1"]},
                   {"test_case_id": "GC-03", "status": "covered", "hunks": ["H2"]},
                   {"test_case_id": "GC-04", "status": "covered", "hunks": ["H1"]},
                   {"test_case_id": "GC-05", "status": "partial", "hunks": []}]
        hunks = {"H1": "raise coupon_minimum_not_met", "H2": "unrelated code"}
        s = pr_runner.score(self.PR, answers, hunks)
        assert s["claims"] == 3 and s["right"] == ["GC-02", "GC-03"]
        assert s["false_claims"] == ["GC-04"] and s["missed"] == []
        # GC-03 is right but the cited hunk does not contain the implementing code
        assert s["evidence_ok"] == ["GC-02"]
        assert s["partial"] == ["GC-05"]

    def test_partial_and_silence_are_not_claims(self):
        s = pr_runner.score(self.PR, [{"test_case_id": "GC-02", "status": "partial"}], {})
        assert s["claims"] == 0 and s["missed"] == ["GC-02", "GC-03"]

    def test_summary_rates_have_no_division_by_zero(self):
        per_pr = [{"score": {"final": pr_runner.score(self.PR, [], {})}}]
        out = pr_runner.summarize(per_pr, "final")
        assert out["precision"] is None and out["recall"] == 0.0 and out["evidence_rate"] is None

    def test_the_old_version_route_removes_a_claim_the_model_made(self):
        pr = {p["id"]: p for p in prfx.PRS}["E"]
        verified = {"covered": [{"test_case_id": "GC-07", "status": "covered", "hunks": ["H1"]}]}
        pseudo = [{"repo": prfx.REPO, "sha": "105", "url": "", "message": pr["title"],
                   "files": pr["files"]}]
        gm = grounding.match_commit_changes(pseudo, prfx.CASES, repo_files=[])
        final, other_version = pr_runner.final_verdicts(pr["files"], prfx.CASES, verified, gm)
        assert "GC-07" in other_version
        assert all(f["test_case_id"] != "GC-07" for f in final)

    def test_only_a_covered_verdict_stays_covered_and_scope_alone_is_partial(self):
        pr = {p["id"]: p for p in prfx.PRS}["A"]
        pseudo = [{"repo": prfx.REPO, "sha": "101", "url": "", "message": pr["title"],
                   "files": pr["files"]}]
        gm = grounding.match_commit_changes(pseudo, prfx.CASES, repo_files=[])
        verified = {"covered": [{"test_case_id": "GC-02", "status": "covered", "hunks": ["H1"]}]}
        final, _ = pr_runner.final_verdicts(pr["files"], prfx.CASES, verified, gm)
        status = {f["test_case_id"]: f["status"] for f in final}
        assert status["GC-02"] == "covered"
        assert set(status) - {"GC-02"} <= set(gm["matches"])
        assert all(s == "partial" for cid, s in status.items() if cid != "GC-02")


class SilentLLM:
    """Answers every batch with no verdicts."""
    def __init__(self):
        self.calls = []

    def chat_json(self, system, user, **kw):
        self.calls.append({"label": "pr-verify", "outcome": "ok", "seconds": 0.1,
                           "prompt_chars": len(user), "response_chars": 12})
        return {"covered": []}


class TestPrRunner:
    def _cfg(self):
        return gen_runner.EvalConfig(model="stub", mongo_uri="", embed_model="stub")

    def test_a_repeat_judges_every_pr_and_reports_both_levels(self):
        run = pr_runner.run_repeat(self._cfg(), 1, llm_factory=SilentLLM)
        assert run["ok"] is True, run.get("error")
        assert [p["pr"] for p in run["per_pr"]] == [p["id"] for p in prfx.PRS]
        fin = run["summary"]["final"]
        assert fin["claims"] == 0 and fin["precision"] is None and fin["recall"] == 0.0
        assert fin["implemented_total"] == sum(len(p["implemented"]) for p in prfx.PRS)
        assert set(run["summary"]) == {"after_citation_check", "final"}
        # a silent model leaves the grounded scope matches as 'partial', never 'covered'
        for item in run["per_pr"]:
            assert all(a["status"] == "partial" for a in item["answers"]["final"])

    def test_a_failing_model_marks_the_repeat_failed_without_raising(self):
        class Boom:
            calls = []
            def chat_json(self, *a, **k):
                raise RuntimeError("secret-token-123 broke")
        # verify_pr_implementation catches model errors per batch, so force a crash elsewhere
        def exploding(llm, pr, cases):
            raise RuntimeError("boom")
        run = pr_runner.run_repeat(self._cfg(), 1, llm_factory=Boom, pipeline=exploding)
        assert run["ok"] is False and "boom" in run["error"]
        assert run["completeness"]["complete"] is False

    def test_a_test_only_pr_gets_no_verdicts(self):
        pr = {"id": "T", "number": 9, "title": "tests", "trap": "x", "implemented": {},
              "files": [{"filename": "tests/test_coupon.py", "status": "added", "additions": 1,
                         "deletions": 0, "patch": "@@ -0,0 +1,1 @@\n+def test_x(): pass"}]}
        out = pr_runner.judge_pr(SilentLLM(), pr, prfx.CASES)
        assert out["notice"] == "test_only_pr" and out["final"] == []

    def test_meta_records_the_fixture_hash_and_never_a_key(self):
        cfg = self._cfg()
        meta = pr_runner.build_meta(cfg, argv=["--model", "stub"], digests={"stub": "abc"},
                                    ollama_version="0.x")
        assert meta["fixture_sha256"] == prfx.fixture_hash()
        assert meta["cases"] == 17 and meta["prs"] == 5
        assert "key" not in str(meta["command"]).lower()

    def test_options(self):
        args = pr_runner.parse_args(["--model", "m", "--repeats", "2", "--capture-replies"])
        assert args.repeats == 2 and args.capture_replies is True
        with pytest.raises(SystemExit):
            pr_runner.parse_args(["--model", "m", "--repeats", "0"])
        with pytest.raises(SystemExit):
            pr_runner.parse_args(["--model", "m", "--call-timeout", "-1"])
