"""Tests for the code-reading half of the e-commerce benchmark: the synthetic repository, its
answer keys, the commit history, the Mind Map and change-impact runner, and the deterministic
check of generated cases. Nothing here needs a model, Ollama or MongoDB.
"""
import ast
import importlib.util
import re
from pathlib import Path

import pytest

from tests.eval import ecommerce_checks as ck
from tests.eval import ecommerce_code_fixtures as codefx
from tests.eval import ecommerce_fixture as docsfx
from tests.eval import ecommerce_pr_fixtures as prfx

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _load("eval_code_analysis_runner", "scripts/eval_code_analysis.py")
gen_runner = _load("eval_generation_runner_code", "scripts/eval_generation.py")


@pytest.fixture(autouse=True)
def _other_test_modules_may_have_imported_the_app(monkeypatch):
    monkeypatch.setattr(runner.base, "LIVE_STATE_MODULES", ())
    monkeypatch.setattr(gen_runner, "LIVE_STATE_MODULES", ())


REPO = dict(codefx.load_repo())
WHOLE = "\n".join(REPO.values())


def doc_texts():
    return {n: (ROOT / docsfx.CORPUS_DIR / n).read_text(encoding="utf-8") for n in docsfx.DOCUMENTS}


# =========================================================================== the repository
class TestRepository:
    def test_it_is_a_small_realistic_backend(self):
        py = [p for p in REPO if p.endswith(".py")]
        assert len(py) >= 25
        assert 600 <= sum(len(REPO[p].splitlines()) for p in py) <= 1500

    def test_every_python_file_parses(self):
        for path, text in REPO.items():
            if path.endswith(".py"):
                ast.parse(text, filename=path)

    def test_the_pr_code_is_identical_to_the_repository_files(self):
        """The PR test and the Mind Map test must be about the same code."""
        for pr in prfx.PRS:
            for file in pr["files"]:
                added = "\n".join(line[1:] for line in file["patch"].split("\n")[1:]) + "\n"
                assert REPO[file["filename"]] == added, file["filename"]

    def test_a_test_file_exists_and_is_left_out_of_the_index(self):
        assert "tests/test_coupons.py" in REPO
        index = runner.build_index(FakeEmbedder())
        paths = {p for (_r, p, _t, _e) in index["mem"]}
        assert "tests/test_coupons.py" not in paths and index["tests_skipped"] == 1
        assert "README.md" not in paths
        assert len(index["mem"]) >= 80

    def test_the_traps_are_really_in_the_code(self):
        pay = REPO["shop/payments.py"]
        assert "Idempotent" in pay and "never charges twice" in pay        # the docstring claims it
        assert "PLACED" not in pay and "idempotency_key" in pay             # the code does not
        assert "def send_cancel_notice" in REPO["shop/notifications.py"]
        assert not [p for p, t in REPO.items() if "send_cancel_notice" in t
                    and p != "shop/notifications.py"]                       # nothing calls it
        assert 'order.status = "cancelled"' in REPO["shop/api/order_cancel.py"]
        assert "set_status" not in REPO["shop/api/order_cancel.py"]         # the cancel route skips the audit
        assert "def set_status" in REPO["shop/orders.py"] and "audit.record" in REPO["shop/orders.py"]
        assert "MAX_SAVED_CARDS = 5" in REPO["shop/api/cards.py"]
        assert "LINK_HOURS = 24" in REPO["shop/api/guest.py"]
        assert "HOLD_MINUTES = 30" in REPO["shop/api/reservations.py"]
        assert "total_cents >= FRAUD_REVIEW_FROM_CENTS" in REPO["shop/fraud.py"]
        assert "total_changed" not in WHOLE and "shipping_method_unavailable" not in WHOLE
        assert "def refund" not in WHOLE and "restocking" not in WHOLE and "RESTOCKING" not in WHOLE
        assert "def compute_refund" not in WHOLE and "discount_share" not in WHOLE      # no refund calculation


# =========================================================================== keys
class TestAnswerKeys:
    def test_there_are_41_cases_and_a_key_for_each(self):
        ids = [c["id"] for c in codefx.CASES]
        assert len(ids) == len(set(ids)) == 41 and set(codefx.KEY) == set(ids)
        counts = {s: sum(1 for k in codefx.KEY.values() if k["status"] == s)
                  for s in ("covered", "partial", "uncovered")}
        assert counts == {"covered": 24, "partial": 10, "uncovered": 7}

    def test_the_first_17_cases_are_the_pr_cases(self):
        assert codefx.CASES[:17] == prfx.CASES

    def test_every_non_uncovered_status_is_proved_by_a_fragment_that_is_in_the_code(self):
        for cid, key in codefx.KEY.items():
            if key["status"] == "uncovered":
                assert key["evidence"] == [], cid
            else:
                assert key["evidence"], cid
                for fragment in key["evidence"]:
                    assert fragment in WHOLE, f"{cid}: {fragment!r} is not in the repository"

    def test_the_key_agrees_with_the_pr_fixture_key_where_the_cases_overlap(self):
        """A case the PR key says is implemented by a PR must be covered at HEAD."""
        implemented = {cid for pr in prfx.PRS for cid in pr["implemented"]}
        for cid in implemented:
            assert codefx.KEY[cid]["status"] == "covered", cid

    def test_the_golden_cases_agree_with_the_api_specification(self):
        """A golden case must not itself invent an endpoint or expect a status the spec does not give."""
        reference = ck.build_reference(doc_texts())
        for case in codefx.CASES:
            wrapped = {"title": case["title"], "preconditions": [],
                       "steps": [{"action": s, "expected": ""} for s in case["steps"]]}
            hard = {f for f, _d in ck.check_case(wrapped, reference)} & ck.HARD
            assert not hard, (case["id"], hard)


# =========================================================================== commits
class TestCommitHistory:
    commits = codefx.build_commits()

    def test_nine_commits_with_real_diffs(self):
        assert [c["id"] for c in self.commits] == [f"C{i}" for i in range(1, 10)]
        assert len({c["sha"] for c in self.commits}) == 9
        for c in self.commits:
            assert c["files"], c["id"]
            for f in c["files"]:
                assert f["patch"].startswith("@@"), (c["id"], f["filename"])
                assert f["additions"] + f["deletions"] > 0

    def test_a_modified_file_exists_at_head_and_a_new_file_does_not(self):
        for c in self.commits:
            for f in c["files"]:
                assert (f["filename"] in REPO) == (f["status"] == "modified"), (c["id"], f["filename"])

    def test_the_impacted_cases_exist_and_quiet_commits_impact_nothing(self):
        ids = set(codefx.KEY)
        for c in self.commits:
            assert set(c["impacted"]) <= ids and set(c["impacted"].values()) <= {"low", "medium", "high"}
        quiet = {c["id"] for c in self.commits if not c["impacted"]}
        assert quiet == {"C3", "C5", "C9"}

    def test_the_rename_commit_changes_no_behaviour(self):
        c3 = next(c for c in self.commits if c["id"] == "C3")
        patch = c3["files"][0]["patch"].split("\n")
        added = [line[1:] for line in patch if line.startswith("+")]
        removed = [line[1:] for line in patch if line.startswith("-")]
        assert [line.replace("amount_to_tax", "taxable") for line in added] == removed

    def test_the_union_keeps_the_highest_risk(self):
        union = codefx.impact_union(self.commits)
        assert union["GC-16"] == "medium" and union["GC-04"] == "high"
        assert set(union) == {"GC-04", "GC-01", "GC-15", "GC-16", "GC-28", "GC-21", "GC-23",
                              "GC-10", "GC-09", "GC-30"}

    def test_the_hash_covers_the_repository_the_key_and_the_commits(self, monkeypatch):
        before = codefx.fixture_hash()
        monkeypatch.setitem(codefx.KEY, "GC-01", {"status": "partial", "evidence": ["x"]})
        assert codefx.fixture_hash() != before


# =========================================================================== fakes
class FakeEmbedder:
    def embed(self, text, task="document"):
        return [float(len(text) % 13) + 1.0, float(text.count("def")) + 1.0, 1.0]


class ScriptedLLM:
    """Answers the Mind Map review and the impact analysis from a script."""
    def __init__(self, verdicts=None, impacted=None):
        self.calls, self.verdicts, self.impacted = [], verdicts or [], impacted or {}

    def chat_json(self, system, user, **kw):
        self.calls.append({"label": "other", "outcome": "ok", "seconds": 0.1,
                           "prompt_chars": len(user), "response_chars": 10})
        if "IMPACTED" in system or "RECENT CODE CHANGES" in user:
            return {"impacted": [{"test_case_id": cid, "reason": "changed", "risk": risk}
                                 for cid, risk in self.impacted.get(self._commit(user), {}).items()]}
        return {"cases": self.verdicts}

    @staticmethod
    def _commit(user):
        ids = re.findall(r"COMMIT (\w{7}) ", user)
        return tuple(ids)


# =========================================================================== scoring: Mind Map
class TestMindMapScoring:
    def test_exact_matches_false_covered_and_evidence(self):
        results = [
            {"test_case_id": "GC-18", "status": "covered", "files": ["shop/api/cart.py"]},       # right, proof in file
            {"test_case_id": "GC-19", "status": "covered", "files": ["shop/audit.py"]},           # right, wrong file
            {"test_case_id": "GC-28", "status": "covered", "files": ["shop/payments.py"]},        # key: uncovered -> false covered
            {"test_case_id": "GC-30", "status": "partial", "files": ["shop/api/cards.py"]},       # right
            {"test_case_id": "GC-32", "status": "uncovered", "files": []},                        # right
        ]
        s = runner.score_mindmap(results)
        assert s["cases"] == 41
        assert s["covered_claims"] == 3 and s["covered_right"] == 2
        assert s["false_covered"] == ["GC-28"] and s["false_covered_on_uncovered"] == ["GC-28"]
        assert s["evidence_ok"] == 1                       # GC-18 cites cart.py, which has cart_full
        assert s["covered_precision"] == round(2 / 3, 4)
        assert s["covered_recall"] == round(2 / 24, 4)
        assert s["confusion"]["uncovered->covered"] == 1 and s["confusion"]["partial->partial"] == 1

    def test_the_job_s_repo_colon_path_citations_are_understood(self):
        """The Mind Map job records a cited file as 'repo:path'. A scorer that compared that with
        a plain path counted every citation as missing (found in the first dry run)."""
        results = [{"test_case_id": "GC-18", "status": "covered", "files": ["shoplane/store:shop/api/cart.py"]},
                   {"test_case_id": "GC-19", "status": "covered", "files": ["other/repo:shop/api/cart.py"]}]
        shop_path = "shop/api/cart.py"
        s = runner.score_mindmap(results)
        by = {p["case"]: p for p in s["per_case"]}
        assert by["GC-18"]["cited"] == ["shop/api/cart.py"] and by["GC-18"]["evidence_ok"] is True
        assert by["GC-19"]["cited"] == [shop_path] and by["GC-19"]["evidence_ok"] is True   # any owner/repo prefix
        s2 = runner.score_mindmap([{"test_case_id": "GC-18", "status": "covered",
                                    "files": ["x3444924-ai/shoplane-benchmark:shop/api/cart.py"]}])
        assert s2["per_case"][17]["cited"] == ["shop/api/cart.py"] and s2["evidence_ok"] == 1
        s3 = runner.score_mindmap([{"test_case_id": "GC-18", "status": "covered", "files": ["nope.py"]}])
        assert s3["evidence_ok"] == 0

    def test_a_case_the_model_never_answered_counts_as_uncovered(self):
        s = runner.score_mindmap([])
        assert s["covered_claims"] == 0 and s["covered_precision"] is None
        assert s["exact_matches"] == 7                     # the seven uncovered cases happen to match

    def test_a_citation_of_a_file_that_does_not_exist_gives_no_evidence(self):
        s = runner.score_mindmap([{"test_case_id": "GC-18", "status": "covered", "files": ["nope.py"]}])
        assert s["covered_right"] == 1 and s["evidence_ok"] == 0


class TestMindMapRun:
    def test_retrieval_covers_the_whole_index_and_orders_it(self):
        embedder = FakeEmbedder()
        index = runner.build_index(embedder)
        excerpts = runner.retrieve_excerpts(index, embedder, codefx.CASES, codefx.requirement_text())
        assert len(excerpts) == len(index["mem"])           # nothing is thrown away, as in the job
        assert all({"repo", "path", "text"} <= set(e) for e in excerpts)

    def test_the_real_review_function_runs_on_the_fixed_code(self):
        verdicts = [{"test_case_id": "GC-18", "status": "covered", "files": ["shop/api/cart.py"],
                     "rationale": "add_to_cart returns cart_full when carts.add_item says so", "confidence": 0.9}]
        res, info = runner.run_mindmap(ScriptedLLM(verdicts=verdicts), FakeEmbedder())
        assert {c["test_case_id"] for c in res["cases"]} == set(codefx.KEY)
        assert info["tests_skipped"] == 1 and info["chunks"] >= 80
        got = {c["test_case_id"]: c for c in res["cases"]}
        assert got["GC-18"]["status"] in ("covered", "partial")
        assert got["GC-28"]["status"] == "uncovered"       # not returned by the model

    def test_a_repeat_reports_scores_and_the_model_calls(self):
        cfg = gen_runner.EvalConfig(model="stub", mongo_uri="", embed_model="stub")
        run = runner.run_repeat(cfg, 1, "mindmap", llm_factory=lambda: ScriptedLLM(),
                                embedder=FakeEmbedder())
        assert run["ok"] is True, run.get("error")
        assert "impact" not in run and run["mindmap"]["score"]["cases"] == 41
        assert run["mindmap"]["score"]["covered_claims"] == 0
        assert run["mindmap"]["index"]["tests_skipped"] == 1
        assert len(run["mindmap"]["verdicts"]) == 41


# =========================================================================== change impact
class TestImpact:
    def test_score_counts_false_alarms_misses_and_risk(self):
        s = runner.score_impact({"GC-04": "high", "GC-01": "medium"}, {}, {"GC-04": "high", "GC-09": "low"})
        assert s["right"] == ["GC-04"] and s["false_alarms"] == ["GC-09"] and s["missed"] == ["GC-01"]
        assert s["risk_agreement"] == 1

    def test_a_grounded_match_wins_over_the_model_risk(self):
        s = runner.score_impact({"GC-04": "high"}, {"GC-04": "high"}, {"GC-04": "low"})
        assert s["risk_agreement"] == 1

    def test_the_summary_separates_quiet_commits(self):
        class W(dict):
            pass
        windows = [{"score": {"right": [], "false_alarms": [], "missed": [], "expected": {}, "risk_agreement": 0}}]
        windows += [{"score": {"right": ["a"], "false_alarms": [], "missed": [], "expected": {"a": "high"},
                               "risk_agreement": 1}},
                    {"score": {"right": [], "false_alarms": ["x", "y"], "missed": [], "expected": {},
                               "risk_agreement": 0}}]
        s = runner.summarize_impact(windows)
        assert s["quiet_commits"] == 1 and s["quiet_commits_with_false_alarm"] == 1
        assert s["false_alarms"] == 2 and s["per_commit_precision"] == round(1 / 3, 4)
        assert s["per_commit_recall"] == 1.0 and s["risk_agreement"] == 1.0

    def test_the_summary_text_matches_the_app_s_format(self):
        commits = codefx.build_commits()[:1]
        text = runner._commit_change_summary(commits)
        assert text.startswith("COMMIT 0000001 [shoplane/store] Limit percent coupons")
        assert "shop/coupons.py (modified, +1/-1)" in text

    def test_ten_windows_are_judged_and_a_silent_model_misses_everything(self):
        windows = runner.run_impact(ScriptedLLM())
        assert len(windows) == 10 and windows[0]["window"] == "all nine commits"
        assert windows[0]["score"]["missed"] and not windows[0]["score"]["right"]
        quiet = [w for w in windows[1:] if not w["score"]["expected"]]
        assert len(quiet) == 3 and all(not w["score"]["false_alarms"] for w in quiet)
        summary = runner.summarize_impact(windows)
        assert summary["false_alarms"] == 0 and summary["per_commit_recall"] == 0.0

    def test_a_model_that_flags_a_quiet_commit_is_caught(self):
        llm = ScriptedLLM(impacted={("0000003",): {"GC-21": "high"}})
        windows = runner.run_impact(llm)
        c3 = next(w for w in windows if w["window"].startswith("C3"))
        assert c3["score"]["false_alarms"] == ["GC-21"]
        assert runner.summarize_impact(windows)["quiet_commits_with_false_alarm"] == 1

    def test_the_options(self):
        args = runner.parse_args(["--model", "m", "--suite", "mindmap", "--repeats", "2"])
        assert args.suite == "mindmap" and args.repeats == 2
        with pytest.raises(SystemExit):
            runner.parse_args(["--model", "m", "--suite", "other"])
        with pytest.raises(SystemExit):
            runner.parse_args(["--model", "m", "--repeats", "0"])

    def test_meta_records_the_fixture_hashes_and_no_key(self):
        cfg = gen_runner.EvalConfig(model="stub", mongo_uri="", embed_model="stub")
        meta = runner.build_meta(cfg, argv=["--model", "stub"], digests={"stub": "abc"},
                                 ollama_version="0.x", suite="both")
        assert meta["fixture_sha256"] == codefx.fixture_hash()
        assert meta["docs_fixture_sha256"] == docsfx.fixture_hash()
        assert meta["cases"] == 41 and meta["commits"] == 9 and meta["repo_files"] == len(REPO)


# =========================================================================== the checker
def case(title, *steps, pre=None):
    return {"title": title, "preconditions": pre or [], "steps": [
        {"action": a, "expected": e} for a, e in steps]}


class TestHallucinationCheck:
    ref = ck.build_reference(doc_texts())

    def test_the_reference_has_the_spec_endpoints_and_their_codes(self):
        eps = self.ref["endpoints"]
        assert len(eps) >= 20
        assert eps[("POST", "/api/v2/cart/coupon")] >= {200, 409, 422}
        assert 204 in eps[("DELETE", "/api/v2/cart/items/{}")]
        assert 403 not in eps[("POST", "/api/v2/orders")]
        assert "admin" not in self.ref["roles_used"] and "host" not in self.ref["roles_used"]

    def flags(self, c):
        return {f for f, _d in ck.check_case(c, self.ref)}

    def hard(self, c):
        return self.flags(c) & ck.HARD

    def test_an_endpoint_the_spec_does_not_define(self):
        c = case("Patch an order", ("PATCH /api/v2/orders/{order_id} is called", "The response status is 200"))
        assert "invented_endpoint" in self.flags(c)

    def test_a_real_endpoint_with_a_path_parameter_is_not_flagged(self):
        c = case("Cancel", ("POST /api/v2/orders/ord_5531/cancel is called", "The response status is 200"))
        assert self.hard(c) == set()
        c = case("Read", ("GET /api/v2/orders/{order_id} is called", "The response status is 404"))
        assert self.hard(c) == set()

    def test_a_status_the_spec_does_not_give_for_that_endpoint(self):
        c = case("Guest cannot order", ("POST /api/v2/orders is called", "The response status is 403"))
        assert "wrong_status" in self.flags(c)

    def test_global_statuses_are_allowed_everywhere(self):
        c = case("No token", ("GET /api/v2/cart is called with no token", "The response status is 401"))
        assert self.hard(c) == set()
        c = case("Too many", ("GET /api/v2/cart is called 61 times", "The response status is 429"))
        assert self.hard(c) == set()

    def test_a_role_that_no_document_uses(self):
        assert "invented_role" in self.flags(case("Admin places an order", ("Sign in as an admin", "ok")))
        assert "invented_role" in self.flags(case("x", ("a user with the 'host' role", "ok")))
        assert "invented_role" not in self.flags(case("A guest places an order", ("Sign in as a guest", "ok")))

    def test_a_number_with_a_unit_that_no_document_states(self):
        assert "invented_number" in self.flags(case("Hold", ("The hold lasts 45 minutes", "ok")))
        assert "invented_number" not in self.flags(case("Hold", ("The hold lasts 15 minutes", "ok")))
        # one away from a documented limit is a boundary test, not an invention
        assert "invented_number" not in self.flags(case("Boundary", ("An order delivered 31 days ago", "ok")))
        assert "invented_number" not in self.flags(case("Boundary", ("Add a 21 items cart", "ok")))
        assert "invented_number" in self.flags(case("Far", ("An order delivered 47 days ago", "ok")))
        assert "invented_number" not in self.flags(case("Limit", ("The cart holds up to 20 different items", "ok")))

    def test_placeholders_and_title_mismatch(self):
        c = case("Coupon is refused", ("Verify that a user can delete the order", "The expected behavior occurs."))
        assert {"placeholder", "title_mismatch"} <= self.flags(c)
        good = case("Only one coupon per order", ("Apply a second coupon code to the order",
                                                  "An error says only one coupon can be applied per order"))
        assert self.flags(good) == set()

    def test_duplicates_and_summary(self):
        a = case("Delete a cart item", ("DELETE /api/v2/cart/items/{sku} is called to delete the cart item", "204"))
        b = case("Remove a cart item again", ("DELETE /api/v2/cart/items/{sku} is called to remove the cart item", "204"))
        c = case("Host places an order", ("POST /api/v2/orders is called to place an order", "201"),
                 pre=["a user with the host role"])
        out = ck.check_cases([a, b, c], doc_texts())
        assert out["cases"] == 3 and out["by_flag"]["duplicate"] == 1
        assert out["hallucinated_cases"] == 1 and out["hallucination_rate"] == round(1 / 3, 4)
        assert out["clean_cases"] == 1 and out["method"] == "deterministic-checks"
        assert out["per_case"][2]["flags"][0]["flag"] == "invented_role"

    def test_the_checker_runs_inside_the_generation_runner_for_the_four_document_corpus(self):
        from tests.test_ecommerce_benchmark import FakeEmbedder as E, FakeStore, StubLLM, documents
        cfg = gen_runner.EvalConfig(model="stub", mongo_uri="mongodb://127.0.0.1:1/?x=1", corpus="ecommerce")
        made = []

        def factory(name):
            store = FakeStore(cfg.mongo_uri, name)
            store.cases = [case("Admin places an order", ("POST /api/v2/orders is called", "201"))]
            made.append(store)
            return store

        def pipeline(**kwargs):
            kwargs["update_job_fn"]("Persisting", 90)
            return {"cases_new": 1, "errors": [], "testgen_filter": {
                "generated": 1, "persisted": 1, "rejected": 0, "rejected_by_reason": {}}}

        run = gen_runner.run_repeat(cfg, 1, documents(), store_factory=factory, llm_factory=StubLLM,
                                    embedder=E(), pipeline_fn=pipeline)
        assert run["ok"] is True, run.get("error")
        assert run["hallucination_check"]["hallucinated_cases"] == 1
        flat = gen_runner.metrics.flatten_run(run)
        assert flat["hallucinated_cases"] == 1 and flat["hallucination_rate"] == 1.0

    def test_the_single_document_corpus_has_no_check(self):
        flat = gen_runner.metrics.flatten_run({"requirement_coverage": {"rate": 0.5}})
        assert "hallucinated_cases" not in flat
