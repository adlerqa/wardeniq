"""A feature built only from Jira tickets must not get an API, status codes or edge cases
the tickets never mention.

Tickets say what a shopper can do and what must hold. They name no routes, tables or
status codes, yet the pipeline's API passes, its "state-corruption edge case" prompt and
its status_code field each ask the model for exactly those, so it supplied them: a cart
epic came back with GET /orders, DELETE /carts/:id and "Bearer valid_token".
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../app")))

from testgen.service import _only_jira_sources  # noqa: E402
from tests.test_rag_evidence_sufficiency import (  # noqa: E402
    ScenarioLLM, ScenarioStore, _run as _run_with,
)
from tests.test_ticket_coverage import TicketLLM, WordEmbedder  # noqa: E402


def _run(store, llm, **params):
    return _run_with(store, llm, WordEmbedder(), **params)

CART_TEXT = (
    "### Jira: EC-16 (Epic) — Shopping cart and guest checkout\n"
    "A cart holds at most 20 distinct lines and 10 units per line.\n"
    "Refreshing the confirmation page does not create a second order.\n"
    "Customers can view their orders after checkout.\n"
)

CART_CHUNKS = [
    ("api", "A cart holds at most 20 distinct lines and 10 units per line."),
    ("e2e", "Refreshing the confirmation page does not create a second order."),
    ("business", "A cart holds at most 20 distinct lines and 10 units per line."),
]

CART_BUSINESS = {"prd": {"requirements": [
    "A cart holds at most 20 distinct lines and 10 units per line.",
    "Refreshing the confirmation page does not create a second order.",
]}}

# What the model made up in the real run: the tickets contain no endpoint, but it
# attached a real sentence from them as the "evidence", which is enough to pass grounding.
INVENTED_API = {"method": "GET", "endpoint": "/orders", "description": "view orders",
                "evidence_quote": "Customers can view their orders after checkout."}

PAYLOAD = {
    "e2e_tests": [],
    "edge_cases": [{
        "title": "A cart holds at most 20 distinct lines",
        "steps": [{"content": "Add a 21st line", "expectedResult": "The line is refused"}],
    }],
    "business_tests": [{
        "title": "Refreshing the confirmation page does not create a second order",
        "steps": [{"content": "Refresh the confirmation page",
                   "expectedResult": "Only one order exists"}],
        "expected_result": {"status_code": 200, "db_changes": [], "side_effects": [],
                            "negative_assertions": ["No second order exists"]},
    }],
}


def _store(source_for):
    store = ScenarioStore(
        name="Shopping cart", summary="Cart and guest checkout", text=CART_TEXT,
        chunks=CART_CHUNKS, business_context=CART_BUSINESS,
    )
    for index, row in enumerate(store.fchunks.rows):
        row["source"] = source_for(index)
    return store


def _llm():
    return TicketLLM(
        [], entities=[{"name": "order"}], apis=[INVENTED_API], e2e_payload=PAYLOAD,
    )


class JiraOnlyHasNoApiDiscovery(unittest.TestCase):
    def test_no_api_is_inferred_or_tested_from_tickets_alone(self):
        store, llm = _store(lambda i: f"jira:EC-{16 + i}"), _llm()
        result = _run(store, llm)
        self.assertEqual(0, result["discovered_api_count"])
        self.assertEqual([], llm.calls_matching("Generate focused API worker test cases"))
        self.assertEqual([], llm.calls_matching("CRUD inference"))
        self.assertEqual([], [c for c in store.created if c.get("type") == "api"])
        self.assertIn("api", result["evidence_insufficient"])

    def test_the_same_text_from_a_document_still_discovers_its_api(self):
        """Control: only the source differs, so the skip is what removed the API."""
        store, llm = _store(lambda i: "prd"), _llm()
        result = _run(store, llm)
        self.assertGreater(result["discovered_api_count"], 0)
        self.assertTrue(llm.calls_matching("Generate focused API worker test cases"))

    def test_an_endpoint_a_ticket_actually_writes_out_is_kept(self):
        store, llm = _store(lambda i: f"jira:EC-{16 + i}"), _llm()
        store.fchunks.rows[0]["text"] = "Placing the order calls POST /v1/orders and returns 201."
        result = _run(store, llm)
        self.assertEqual(1, result["discovered_api_count"])


class JiraOnlyKeepsWhatTicketsState(unittest.TestCase):
    def test_edge_and_business_cases_from_ticket_rules_are_kept(self):
        store = _store(lambda i: f"jira:EC-{16 + i}")
        result = _run(store, _llm())
        titles = {case["title"] for case in store.created}
        self.assertIn("A cart holds at most 20 distinct lines", titles)
        self.assertIn("Refreshing the confirmation page does not create a second order", titles)
        self.assertNotIn("edge", result.get("evidence_insufficient", []))

    def test_a_status_code_the_tickets_never_gave_is_not_stored(self):
        store = _store(lambda i: f"jira:EC-{16 + i}")
        _run(store, _llm())
        for case in store.created:
            self.assertNotIn("status_code", (case.get("metadata") or case).get("expected_result") or {})

    def test_documents_keep_their_status_codes(self):
        store = _store(lambda i: "prd")
        _run(store, _llm())
        codes = [(case.get("metadata") or case).get("expected_result", {}).get("status_code")
                 for case in store.created]
        self.assertIn(200, codes)

    def test_the_prompts_tell_the_model_the_source_is_tickets(self):
        store, llm = _store(lambda i: f"jira:EC-{16 + i}"), _llm()
        _run(store, llm)
        e2e = llm.calls_matching("Generate E2E flows, edge cases, and business rule tests")
        self.assertTrue(e2e and all("SOURCE IS JIRA TICKETS ONLY" in call for call in e2e))

    def test_documents_get_no_such_notice(self):
        store, llm = _store(lambda i: "prd"), _llm()
        _run(store, llm)
        self.assertFalse(any("SOURCE IS JIRA TICKETS ONLY" in call for call in llm.calls))


OLD_CASES = {
    "old-api": {"id": "old-api", "title": "Retrieve all orders successfully", "type": "api",
                "steps": [], "metadata": {"expected_result": {"status_code": 200}}},
    "old-code": {"id": "old-code", "title": "Cart refuses an eleventh unit of one product",
                 "type": "functional", "steps": [],
                 "metadata": {"expected_result": {"status_code": 400, "db_changes": []}}},
    "old-ok": {"id": "old-ok", "title": "A cart holds at most 20 distinct lines",
               "type": "functional", "steps": [], "metadata": {"expected_result": {"db_changes": []}}},
}


class NewVersionStore(ScenarioStore):
    """Version 2 of a feature whose version 1 was written before the tickets-only rule."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.feature = {**self.feature, "version": 2, "group_id": "g1"}
        self.features.find_one = lambda query, *a, **k: {"_id": "prev"}

    def get_feature_cases(self, feature_id):
        return list(OLD_CASES.values())


class NewVersionDoesNotCarryInventions(unittest.TestCase):
    def _carried(self, source_for):
        store = NewVersionStore(
            name="Shopping cart", summary="Cart and guest checkout", text=CART_TEXT,
            chunks=CART_CHUNKS, business_context=CART_BUSINESS,
        )
        for index, row in enumerate(store.fchunks.rows):
            row["source"] = source_for(index)
        picks = [{"reference_key": key, "title": case["title"], "mode": "INHERIT_EXACT"}
                 for key, case in OLD_CASES.items()]
        result = _run(store, ScenarioLLM(e2e_payload=PAYLOAD, inherited_tests=picks))
        carried = [case_id for _, case_id, origin, _ in store.associations if origin == "carried"]
        return carried, result

    def test_an_old_api_test_and_an_old_status_code_stay_behind(self):
        carried, _ = self._carried(lambda i: f"jira:EC-{16 + i}")
        self.assertEqual(["old-ok"], carried)

    def test_a_version_built_from_documents_still_carries_everything(self):
        carried, _ = self._carried(lambda i: "prd")
        self.assertEqual(sorted(OLD_CASES), sorted(carried))


class WhichFeaturesCountAsJiraOnly(unittest.TestCase):
    def test_all_jira_sources(self):
        self.assertTrue(_only_jira_sources([{"source": "jira:EC-1"}, {"source": "jira:EC-2"}]))

    def test_a_document_alongside_tickets_is_not_jira_only(self):
        self.assertFalse(_only_jira_sources([{"source": "jira:EC-1"}, {"source": "prd.md"}]))

    def test_no_chunks_is_not_jira_only(self):
        self.assertFalse(_only_jira_sources([]))


if __name__ == "__main__":
    unittest.main()
