"""A feature built from Jira tickets gets API tests on the endpoints its code declares.

Tickets name no endpoints, and asking the model for some made them up
(tests/test_jira_only_generation.py), so such features got no API tests at all. The
endpoints are in the project's code index: testgen/code_apis.py reads their declarations
with regular expressions and ties them to the feature through the tickets' pull requests.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../app")))

from testgen.code_apis import (  # noqa: E402
    _PREFILTER as PREFILTER, code_api_surface, declared_endpoints, defined_names, sections,
)
from testgen.prompt_builder import build_jira_only_notice  # noqa: E402
from tests.test_jira_only_generation import _llm, _store  # noqa: E402
from tests.test_rag_evidence_sufficiency import _run as _run_with  # noqa: E402
from tests.test_ticket_coverage import WordEmbedder  # noqa: E402

REPO = "acme/app"

ORDERS_LIST = """exports.listOrders = functions.https.onRequest(opts, wrap(async (req, res) => {
  const uid = await currentUser(req);
  if (req.query && req.query.refundTotals === 'true') {
    res.status(200).json({ totals: await refundTotalsFor(db, uid) });
    return;
  }
  res.status(200).json({ orders: [] });
}));"""

ORDER_CREATE = """exports.createOrder = functions.https.onRequest(opts, wrap(async (req, res) => {
  const uid = await currentUser(req);
  const { sku, quantity } = req.body;
  if (!sku) throw httpError(400, 'sku is required');
  res.status(201).json({ order: { sku, quantity, giftWrap: true } });
}));"""

REFUNDS = """async function refundTotalsFor(db, uid) {
  const snap = await db.collection('refunds').where('userId', '==', uid).get();
  return snap.size;
}"""

BILLING = """exports.getInvoices = functions.https.onCall(async (request) => {
  return { invoices: [] };
});"""


class FakeColl:
    def __init__(self, rows):
        self.rows = rows

    def find(self, query=None, projection=None):
        query = query or {}
        out = []
        for row in self.rows:
            ok = True
            for key, cond in query.items():
                value = row.get(key)
                if isinstance(cond, dict) and "$regex" in cond:
                    ok = ok and bool(re.search(cond["$regex"], value or ""))
                elif isinstance(cond, dict) and "$in" in cond:
                    ok = ok and value in cond["$in"]
                else:
                    ok = ok and value == cond
            if ok:
                out.append(dict(row))
        return out

    def aggregate(self, pipeline):
        raise RuntimeError("no vector search in tests")


def _chunk(path, text):
    return {"project_id": "project-1", "repo": REPO, "path": path, "text": text,
            "embedding": None}


def _pr(title, head_ref, files):
    return {"project_id": "project-1", "repo_full_name": REPO, "title": title,
            "head_ref": head_ref, "changed_files": files}


class CodeStore:
    def __init__(self, chunks, prs):
        self.code_chunks = FakeColl(chunks)
        self.prs = FakeColl(prs)


def _code_store():
    return CodeStore(
        [_chunk("functions/src/orders.js", ORDERS_LIST),
         _chunk("functions/src/orders.js", ORDER_CREATE),
         _chunk("functions/src/refunds.js", REFUNDS),
         _chunk("functions/src/billing.js", BILLING)],
        [_pr("BK-10: gift wrap by default", "BK-10", ["functions/src/orders.js"]),
         _pr("BK-11: refund totals", "BK-11-counts",
             ["functions/src/refunds.js", "functions/src/tests/refunds.test.js"]),
         _pr("BK-12: scrolling", "BK-12", ["lib/app/scroll.dart"])])


TICKETS = """### Jira: BK-9 (Epic) — Shopper feedback
A collection of requests from shoppers about orders and refunds, grouped as one epic.
### Jira: BK-10 (Story) — Orders: gift wrap new orders by default
A new order is gift wrapped unless the shopper turns gift wrap off at checkout.
### Acceptance criteria
Creating an order with a product turns gift wrap on.
### Jira: BK-11 (Story) — Orders: show refund totals on the orders page
The orders page shows how many refunds a shopper has had across all their orders.
### Jira: BK-12 (Bug) — App: keyboard and trackpad scrolling
Every page scrolls with the keyboard arrows and with a trackpad, the same on all screens.
### Jira: BK-13 (Story) — Billing: download invoices
Account owners can download their invoices from the billing page as PDF files.
"""


class DeclarationsAreReadFromCode(unittest.TestCase):
    def test_firebase_http_functions_are_endpoints(self):
        listed = declared_endpoints(ORDERS_LIST)
        self.assertEqual([("GET", "/listOrders", "firebase_onRequest")],
                         [(e["method"], e["endpoint"], e["kind"]) for e in listed])
        self.assertEqual("POST", declared_endpoints(ORDER_CREATE)[0]["method"])

    def test_a_callable_is_always_post(self):
        self.assertEqual([("POST", "/getInvoices", "firebase_onCall")],
                         [(e["method"], e["endpoint"], e["kind"])
                          for e in declared_endpoints(BILLING)])

    def test_v2_functions_and_express_routes(self):
        code = ("exports.ping = onRequest(async (req, res) => { res.send('ok'); });\n"
                "router.delete('/v1/carts/:id', removeCart);\n")
        self.assertEqual({("POST", "/ping"), ("DELETE", "/v1/carts/:id")},
                         {(e["method"], e["endpoint"]) for e in declared_endpoints(code)})

    def test_a_handler_ends_at_the_next_top_level_statement(self):
        code = ORDERS_LIST + "\n\nfunction unrelatedHelper() {\n  return 1;\n}\n"
        body = declared_endpoints(code)[0]["body"]
        self.assertIn("refundTotalsFor", body)
        self.assertNotIn("unrelatedHelper", body)

    def test_an_object_get_is_not_a_route(self):
        self.assertEqual([], declared_endpoints("const v = settings.get('limit');"))

    def test_defined_names(self):
        self.assertEqual({"refundTotalsFor"}, defined_names(REFUNDS))


class HandlerCodeIsBoundedInEveryFramework(unittest.TestCase):
    """Review of #370: each handler's code must be its own, whatever the framework."""

    def test_fastapi_route_gets_its_function_body(self):
        code = ('@router.post("/orders")\n'
                'async def create_order(body: OrderIn):\n'
                '    if body.qty > 10:\n'
                '        raise HTTPException(status_code=422, detail="too many")\n'
                '    return {"ok": True}\n\n\n'
                '@router.get("/orders/{oid}")\n'
                'async def get_order(oid: str):\n'
                '    return {"id": oid}\n')
        by = {(e["method"], e["endpoint"]): e["body"] for e in declared_endpoints(code)}
        self.assertIn('status_code=422', by[("POST", "/orders")])
        self.assertIn('return {"ok": True}', by[("POST", "/orders")])
        self.assertNotIn("get_order", by[("POST", "/orders")])
        self.assertIn('return {"id": oid}', by[("GET", "/orders/{oid}")])

    def test_a_wrapped_python_signature_and_stacked_decorators(self):
        code = ('@router.post("/refunds")\n'
                '@requires_role("admin")\n'
                'async def refund(\n'
                '    order_id: str,\n'
                '    reason: str,\n'
                '):\n'
                '    raise HTTPException(status_code=409)\n'
                'def unrelated():\n'
                '    pass\n')
        body = declared_endpoints(code)[0]["body"]
        self.assertIn("status_code=409", body)
        self.assertNotIn("unrelated", body)

    def test_firebase_v1_with_region_and_runwith(self):
        region = ("exports.refund = functions.region('europe-west1').https.onRequest("
                  "async (req, res) => {\n  res.status(200).json({ ok: req.body.id });\n});\n")
        run_with = ("exports.refund2 = functions.runWith({memory: '1GB'}).https.onCall("
                    "async (data) => {\n  return { ok: true };\n});\n")
        chained = ("exports.refund3 = functions.region('us-east1').runWith({ timeoutSeconds: 60 })"
                   ".https.onRequest((req, res) => res.send('ok'));\n")
        found = [(e["method"], e["endpoint"], e["kind"]) for e in
                 declared_endpoints(region + run_with + chained)]
        self.assertEqual([("POST", "/refund", "firebase_onRequest"),
                          ("POST", "/refund2", "firebase_onCall"),
                          ("POST", "/refund3", "firebase_onRequest")], found)
        self.assertIn("req.body.id", declared_endpoints(region)[0]["body"])
        self.assertTrue(all(re.search(PREFILTER, t) for t in (region, run_with, chained)))

    def test_spring_methods_do_not_swallow_the_next_one(self):
        code = ('@RestController\n@RequestMapping("/api")\npublic class OrderController {\n'
                '    @PostMapping("/orders")\n'
                '    public ResponseEntity<Order> create(@RequestBody Order o) {\n'
                '        if (o == null) { return ResponseEntity.badRequest().build(); }\n'
                '        return ResponseEntity.status(201).body(o);\n    }\n\n'
                '    @GetMapping("/orders/{id}")\n'
                '    public ResponseEntity<Order> get(@PathVariable String id) {\n'
                '        return ResponseEntity.status(404).build();\n    }\n}\n')
        by = {(e["method"], e["endpoint"]): e["body"] for e in declared_endpoints(code)}
        self.assertEqual({("POST", "/api/orders"), ("GET", "/api/orders/{id}")}, set(by))
        self.assertIn("status(201)", by[("POST", "/api/orders")])
        self.assertNotIn("404", by[("POST", "/api/orders")])

    def test_express_routes_inside_a_function(self):
        code = ("module.exports = (app) => {\n"
                "  app.post('/orders', async (req, res) => {\n    res.status(201).json({ id: 1 });\n  });\n"
                "  app.get('/orders/:id', async (req, res) => {\n    res.status(404).end();\n  });\n};\n")
        by = {(e["method"], e["endpoint"]): e["body"] for e in declared_endpoints(code)}
        self.assertIn("201", by[("POST", "/orders")])
        self.assertNotIn("404", by[("POST", "/orders")])

    def test_flask_route_with_methods(self):
        code = ('@app.route("/login", methods=["POST"])\ndef login():\n'
                '    if not request.json.get("user"):\n        return {"error": "user required"}, 400\n'
                '    return {"ok": True}\n\n@app.route("/health")\ndef health():\n    return "ok"\n')
        by = {(e["method"], e["endpoint"]): e["body"] for e in declared_endpoints(code)}
        self.assertEqual({("POST", "/login"), ("GET", "/health")}, set(by))
        self.assertIn("400", by[("POST", "/login")])
        self.assertNotIn("health", by[("POST", "/login")])

    def test_nestjs_bare_decorators_with_controller_prefix(self):
        code = ("@Controller('items')\nexport class ItemsController {\n"
                "  @Post()\n  create(@Body() dto: CreateItemDto) {\n"
                "    if (!dto.name) { throw new BadRequestException('name'); }\n"
                "    return this.items.create(dto);\n  }\n\n"
                "  @Get(':id')\n  findOne(@Param('id') id: string) {\n    return this.items.find(id);\n  }\n}\n")
        by = {(e["method"], e["endpoint"]): e["body"] for e in declared_endpoints(code)}
        self.assertEqual({("POST", "/items"), ("GET", "/items/:id")}, set(by))
        self.assertIn("BadRequestException", by[("POST", "/items")])
        self.assertNotIn("findOne", by[("POST", "/items")])


class TheFeatureIsSplitIntoItsSources(unittest.TestCase):
    def test_tickets_split_and_their_own_headings_stay_inside(self):
        titles = [title for title, _ in sections(TICKETS)]
        self.assertEqual(5, len(titles))
        self.assertTrue(titles[1].startswith("Jira: BK-10"))
        self.assertIn("Creating an order with a product", sections(TICKETS)[1][1])

    def test_text_without_headings_is_one_section(self):
        self.assertEqual(1, len(sections("A plain requirement long enough to count. " * 4)))


class EndpointsFollowTheTicketsPullRequests(unittest.TestCase):
    def setUp(self):
        self.apis = code_api_surface(_code_store(), WordEmbedder(), "project-1", TICKETS)
        self.by_endpoint = {api["endpoint"]: api for api in self.apis}

    def test_endpoints_in_a_file_the_ticket_changed(self):
        self.assertIn("/createOrder", self.by_endpoint)
        self.assertTrue(self.by_endpoint["/createOrder"]["matched_to"].startswith("Jira: BK-10"))
        self.assertIn("BK-10's pull requests changed",
                      self.by_endpoint["/createOrder"]["matched_by"])

    def test_an_endpoint_calling_a_helper_the_ticket_changed(self):
        apis = code_api_surface(_code_store(), WordEmbedder(), "project-1",
                                TICKETS.split("### Jira: BK-12")[0].split("### Jira: BK-10")[0]
                                + "### Jira: BK-11 (Story) — Orders: show refund totals\n"
                                + "The orders page shows how many refunds a shopper has had "
                                  "across all their orders, on every visit.\n")
        self.assertEqual(["/listOrders"], [api["endpoint"] for api in apis])
        self.assertEqual("calls code BK-11's pull requests changed", apis[0]["matched_by"])

    def test_a_ui_only_ticket_gets_no_endpoint(self):
        self.assertFalse([api for api in self.apis if "BK-12" in api["matched_to"]])

    def test_a_ticket_without_pull_requests_needs_strong_similarity(self):
        # BK-13 shares no rare word with getInvoices' callers and no similar helper is
        # found (no vector search here), so nothing is guessed for it.
        self.assertNotIn("/getInvoices", self.by_endpoint)

    def test_each_endpoint_carries_its_handler_code(self):
        code = self.by_endpoint["/createOrder"]["handler_code"]
        self.assertIn("sku is required", code)
        self.assertEqual("code", self.by_endpoint["/createOrder"]["source"])

    def test_the_limit_holds(self):
        apis = code_api_surface(_code_store(), WordEmbedder(), "project-1", TICKETS, limit=1)
        self.assertEqual(1, len(apis))

    def test_no_code_index_means_no_endpoints(self):
        self.assertEqual([], code_api_surface(object(), WordEmbedder(), "project-1", TICKETS))


# ---- the generation pipeline ---------------------------------------------------------

CODE_API_TEST = {
    "title": "Creating an order with a product turns gift wrap on",
    "intent": "createOrder stores giftWrap true for a new order",
    "test_suite": "Regression", "priority": "High", "method": "POST",
    "endpoint": "/createOrder",
    "steps": [{"content": "POST /createOrder with a sku and a quantity",
               "expectedResult": "The response is 201 and the order has giftWrap true"}],
    "expected_result": {"status_code": 201, "db_changes": [], "side_effects": [],
                        "negative_assertions": []},
}


def _jira_store_with_code():
    store = _store(lambda i: f"jira:BK-{10 + i}")
    store.feature["text"] = TICKETS
    code = _code_store()
    store.code_chunks, store.prs = code.code_chunks, code.prs
    return store


class TicketFeaturesGetApiTestsFromCode(unittest.TestCase):
    def setUp(self):
        self.store = _jira_store_with_code()
        self.llm = _llm()
        self.llm._api_tests = [CODE_API_TEST]
        self.result = _run_with(self.store, self.llm, WordEmbedder())

    def test_the_code_endpoints_are_the_api_surface(self):
        self.assertGreater(self.result["discovered_api_count"], 0)
        self.assertNotIn("api", self.result.get("evidence_insufficient", []))
        found = {api["endpoint"] for api in self.result["code_apis"]}
        self.assertIn("/createOrder", found)

    def test_the_model_never_guesses_an_endpoint(self):
        self.assertEqual([], self.llm.calls_matching("CRUD inference"))
        self.assertNotIn("/orders", {api["endpoint"] for api in self.result["code_apis"]})

    def test_the_api_prompt_carries_the_handler_code(self):
        prompts = self.llm.calls_matching("Generate focused API worker test cases")
        self.assertTrue(prompts)
        self.assertTrue(any("ENDPOINTS READ FROM CODE" in p and "sku is required" in p
                            for p in prompts))

    def test_the_api_test_is_stored_with_the_status_code_its_handler_returns(self):
        api_cases = [c for c in self.store.created if c.get("type") == "api"]
        self.assertTrue(api_cases)
        codes = [(c.get("metadata") or c).get("expected_result", {}).get("status_code")
                 for c in api_cases]
        self.assertIn(201, codes)

    def test_other_cases_still_lose_invented_status_codes(self):
        for case in self.store.created:
            if case.get("type") != "api":
                self.assertNotIn("status_code",
                                 (case.get("metadata") or case).get("expected_result") or {})

    def test_the_tickets_notice_names_the_code_endpoints_as_the_only_api(self):
        e2e = self.llm.calls_matching("Generate E2E flows, edge cases, and business rule tests")
        self.assertTrue(e2e)
        self.assertTrue(all("endpoints read from the repository's code" in c for c in e2e))
        self.assertTrue(all("handler_code" not in c.split("SOURCE IS JIRA TICKETS ONLY")[0]
                            for c in e2e))


class TheNoticeWithoutCodeIsUnchanged(unittest.TestCase):
    def test_no_code_endpoints_keeps_the_no_api_rule(self):
        notice = build_jira_only_notice({"flags": {"jiraOnly": True}})
        self.assertIn("They describe no API, database, service or status codes", notice)
        self.assertNotIn("read from the repository's code", notice)


if __name__ == "__main__":
    unittest.main()
