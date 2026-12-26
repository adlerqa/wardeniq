"""Automation coverage that reads the tests.

A generated test case is "automated" only when an automated test in a connected repo:
  1. runs END TO END: drives the running application through its UI (Playwright, Cypress,
     WebdriverIO, Selenium, Puppeteer, Cucumber) or calls its HTTP API over the network,
     without stubbing the backend;
  2. performs the case's steps; and
  3. ASSERTS the case's expected result, shown by an assertion line copied from the test's
     own code that is found in that code.

The test's code is what decides this, never its name. Earlier the scan compared names only:
any test whose name shared ~18% of its words with a case counted as covering it, so a
"login with valid credentials" test covered "reset password with a valid email", and
feature automation figures of 90% sat next to code coverage of 20-30%.

Flow, per feature:
  classify_test()    deterministic: e2e / integration / unit / manual, plus whether the code
                     asserts anything. Only e2e tests that assert can cover a case.
  candidates()       BM25 over each test's name, suite and CODE (not the name alone); a test
                     needs real word overlap with the case to be a candidate at all.
  verify_cases()     the LLM reads the candidates' code next to the case's steps and expected
                     result, and returns a verdict plus the assertion line it relied on.
  ground_decision()  the verdict is checked against the code: the quoted assertion must be in
                     the chosen test, the test must be e2e, and it must assert. An unsupported
                     "verified" becomes "partial" (needs review); a non-e2e test is "not_e2e".

Statuses: covered | partial | not_e2e | missing | unverified (the LLM call failed; candidates
are shown, nothing is counted). Only "covered" counts toward the percentage.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter

LEVEL_E2E, LEVEL_INTEGRATION, LEVEL_UNIT, LEVEL_MANUAL = "e2e", "integration", "unit", "manual"

# --- what a test is ------------------------------------------------------------------------
_BROWSER_FILE = re.compile(
    r"@playwright/test|from\s+playwright|playwright\.sync_api|playwright\.async_api|\bcypress\b|"
    r"webdriverio|@wdio/|\bselenium\b|\bwebdriver\b|puppeteer|nightwatch|testcafe|@testing-library/cypress",
    re.I)
_BROWSER_ACTION = re.compile(
    r"\bpage\.(?:goto|locator|getBy\w+|click|fill|type|press|check|select_option|selectOption|"
    r"get_by_\w+|wait_for_\w+|waitFor\w+)\s*\(|\bcy\.(?:visit|get|contains|click|type|request|"
    r"findBy\w+|findAllBy\w+)\s*\(|\bbrowser\.(?:url|\$\$?|click|navigateTo)\s*\(|"
    r"\bdriver\.(?:get|find_element|findElement|navigate)\b|\bBy\.(?:id|css|xpath|name|cssSelector)\b|"
    r"\bawait\s+\$\(\s*['\"]|\bI\.(?:amOnPage|click|see)\s*\(", re.I)
_HTTP_CALL = re.compile(
    r"\brequest\.(?:get|post|put|patch|delete|fetch|head)\s*\(|\bapiContext\.\w+\s*\(|"
    r"\b(?:axios|got|ky|superagent)\.(?:get|post|put|patch|delete|request)\s*\(|\baxios\s*\(|"
    r"(?<![\w.])fetch\s*\(\s*[`'\"]?(?:https?:|\$\{|BASE|base|API|api|process\.env)|"
    r"\brequests\.(?:get|post|put|patch|delete|request|Session)\b|\bhttpx\.(?:get|post|put|patch|delete|"
    r"request|Client|AsyncClient)\b|\bgiven\(\)\s*\.|\bRestAssured\b|\bTestRestTemplate\b|\bWebTestClient\b|"
    r"\bpm\.(?:sendRequest|response|expect|test)\b|\bcy\.request\s*\(|\bhttp\.(?:get|post|put|patch|del|request)\s*\(",
    re.I)
# Runs the app inside the test process (no network, no deployed app): integration, not e2e.
_IN_PROCESS = re.compile(
    r"\bsupertest\b|\brequest\(\s*(?:app|server|api)\b|\bTestClient\s*\(|from\s+fastapi\.testclient|"
    r"\bapp\.test_client\s*\(|\bself\.client\.(?:get|post|put|patch|delete)\s*\(|django\.test|"
    r"\bMockMvc\b|@WebMvcTest|@DataJpaTest|\binject\(\s*\{|\bapp\.inject\s*\(|httpx\.ASGITransport|ASGITransport",
    re.I)
_MOCKS = re.compile(
    r"\bjest\.mock\s*\(|\bvi\.mock\s*\(|\bsinon\.|\bunittest\.mock\b|\bMagicMock\b|\bmocker\.patch\b|"
    r"@patch\b|@mock\.patch|\bMockito\b|@MockBean\b|@Mock\b|\bnock\s*\(|\bsetupServer\s*\(|\bmsw\b|"
    r"\bmonkeypatch\.|\bMockTransport\b|\brespx\b|@responses\.activate|\bresponses\.add\b|\brequests_mock\b|"
    r"\bhttpretty\b|\bvcr\b|\bwiremock\b|\bjest\.spyOn\b|\bvi\.spyOn\b|\bvi\.fn\b|\bjest\.fn\b",
    re.I)
_COMPONENT = re.compile(
    r"@testing-library/(?:react|vue|svelte|angular|preact)|@vue/test-utils|\benzyme\b|"
    r"\b(?:shallow|mount)\s*\(\s*<|\brender\s*\(\s*<|TestBed\.configureTestingModule", re.I)
# The backend replaced by canned responses inside a UI test: the UI is real, the system is not.
_STUBBED_BACKEND = re.compile(
    r"\.fulfill\s*\(|cy\.intercept\s*\([^)]*(?:fixture|statusCode|body)\b|cy\.intercept\s*\([^,]+,[^,]+,\s*\{|"
    r"cy\.stub\s*\(|\.route\s*\([^)]*\)\s*\.respond", re.I | re.S)
_ASSERTION = re.compile(
    r"\bexpect\s*\(|\bassert\b|\bassert[A-Z]\w*\s*\(|\.should\s*\(|\bshould\.|\.to(?:Have|Be|Equal|Contain|Match)\w*\s*\(|"
    r"\bAssert\.\w+\s*\(|\bverify\s*\(|\bpm\.expect\b|\bpm\.test\b|\bcy\.contains\s*\(|\.statusCode\s*\(\s*\d|"
    r"^\s*(?:Then|And|But)\s+\S", re.M)


def classify_test(test: dict, file_text: str = "") -> dict:
    """Decide what kind of test this is from its code and its file.

    Returns {"level", "reason", "asserts"}. `level` is e2e | integration | unit | manual.
    The file text matters because set-up lives outside the test body: imports, a
    `beforeEach` that opens the page, a `page.route(...).fulfill` that stubs every call.
    """
    framework = test.get("framework", "")
    body = test.get("body") or ""
    whole = f"{file_text}\n{body}"
    asserts = bool(_ASSERTION.search(body))

    if framework == "Markdown":
        return {"level": LEVEL_MANUAL, "reason": "a written test case, not an automated test", "asserts": False}
    if framework == "JSON" and not re.search(r"pm\.(?:expect|test)|\"assert", body):
        return {"level": LEVEL_MANUAL, "reason": "test data in JSON with no assertions to run", "asserts": False}
    if framework == "Cucumber":
        return {"level": LEVEL_E2E, "reason": "Cucumber scenario (its Then steps state the checks)",
                "asserts": asserts}

    browser = bool(_BROWSER_ACTION.search(body)) or (
        bool(_BROWSER_FILE.search(whole)) and bool(_BROWSER_ACTION.search(whole)))
    if browser:
        if _STUBBED_BACKEND.search(whole):
            return {"level": LEVEL_INTEGRATION,
                    "reason": "drives the UI but replaces the backend with canned responses",
                    "asserts": asserts}
        return {"level": LEVEL_E2E, "reason": "drives the running app in a browser", "asserts": asserts}
    if _IN_PROCESS.search(whole):
        return {"level": LEVEL_INTEGRATION, "reason": "runs the app inside the test process, not the deployed app",
                "asserts": asserts}
    if _HTTP_CALL.search(body) or (_HTTP_CALL.search(whole) and not _MOCKS.search(whole)):
        if _MOCKS.search(whole):
            return {"level": LEVEL_INTEGRATION, "reason": "calls an API with parts of the system mocked",
                    "asserts": asserts}
        return {"level": LEVEL_E2E, "reason": "calls the running app's HTTP API", "asserts": asserts}
    if _COMPONENT.search(whole):
        return {"level": LEVEL_UNIT, "reason": "renders a single UI component", "asserts": asserts}
    if _MOCKS.search(whole):
        return {"level": LEVEL_UNIT, "reason": "tests code in isolation with mocks", "asserts": asserts}
    return {"level": LEVEL_UNIT, "reason": "calls application code directly (no browser, no HTTP)",
            "asserts": asserts}


def can_cover(test: dict) -> bool:
    """Only a running, end-to-end test that asserts something can ever cover a case."""
    return test.get("level") == LEVEL_E2E and bool(test.get("asserts")) and not test.get("skipped")


# --- finding candidates (by code, not by name) -------------------------------------------------
_STOP = {"a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "with", "should", "must", "be",
         "is", "are", "by", "when", "then", "given", "test", "case", "verify", "check", "ensure", "via",
         "as", "if", "it", "that", "this", "can", "user", "users", "page", "await", "const", "let", "var",
         "async", "function", "return", "expect", "assert", "true", "false", "null", "none", "self",
         "new", "from", "import", "describe", "def", "click", "get", "set", "has", "have", "into", "after",
         "before", "each", "all", "not", "no", "valid", "invalid", "successfully", "correctly", "see",
         "shown", "displayed", "able"}


def _tokens(text: str) -> list[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "")
    return [t for t in re.findall(r"[a-z0-9]+", s.lower()) if len(t) >= 3 and t not in _STOP]


class _BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.docs = [Counter(d) for d in docs]
        self.lens = [len(d) for d in docs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df = Counter(t for d in self.docs for t in d)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def score(self, query: list[str], i: int) -> float:
        d, ln = self.docs[i], self.lens[i]
        s = 0.0
        for t in set(query):
            f = d.get(t)
            if f:
                s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * ln / (self.avg or 1)))
        return s


def case_query(case: dict) -> str:
    steps = " ".join(case.get("steps") or [])
    expected = (case.get("metadata") or {}).get("expected_result") or ""
    return f"{case.get('title', '')} {steps} {expected}"


def build_index(tests: list[dict]) -> _BM25:
    return _BM25([_tokens(f"{t.get('title', '')} {t.get('suite', '')} {t.get('body', '')}") for t in tests])


def candidates(case: dict, tests: list[dict], index: _BM25, top_k: int = 4, min_shared: int = 2) -> list[dict]:
    """The tests most likely to perform this case, ranked by BM25 over their code.

    A test must share at least `min_shared` distinctive words with the case (title, steps or
    expected result) to be shown to the reviewer at all: no overlap, no LLM call.
    Tests that can never cover (unit, integration, manual, skipped, no assertion) still rank,
    so the report can say "only a unit test checks this".
    """
    q = _tokens(case_query(case))
    if not q:
        return []
    qs = set(q)
    scored = []
    for i, t in enumerate(tests):
        # no code stored (a repo last scanned before tests were read): nothing to judge, rescan it
        if t.get("level") == LEVEL_MANUAL or t.get("skipped") or not t.get("body"):
            continue
        shared = qs & set(index.docs[i])
        if len(shared) < min_shared:
            continue
        scored.append((index.score(q, i) + (0.5 if can_cover(t) else 0.0), i))
    scored.sort(reverse=True)
    return [tests[i] for _, i in scored[:top_k]]


# --- the reviewer -----------------------------------------------------------------------------
_SYS = (
    "You are a strict QA lead auditing test automation. For each manual test case you get the "
    "code of a few automated tests. Decide whether one of them really verifies the case END TO "
    "END: it must perform the case's steps against the running application and ASSERT the "
    "case's expected result. A similar test name is not evidence; only the code is. A test that "
    "only reaches the same page, checks something else, or never checks the expected result does "
    "NOT verify the case. Return JSON only."
)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def body_budget(llm, top_k: int) -> tuple[int, int]:
    """(cases per call, code chars per candidate) that fit this provider's prompt budget."""
    try:
        import coverage as cov
        budget = cov.excerpt_total_chars(llm)
    except Exception:  # noqa: BLE001
        budget = 24000
    per_case = max(1, top_k) * 1800
    batch = max(1, min(4, budget // per_case))
    per_body = max(500, min(3000, budget // (batch * max(1, top_k))))
    return batch, per_body


def _prompt(items: list[dict]) -> str:
    return (
        "For each item, read the candidate tests' code and decide:\n"
        "- verdict \"verified\": one test performs the case's steps against the running app and asserts "
        "the expected result;\n"
        "- verdict \"partial\": a test performs some of the steps or checks only part of the expected result;\n"
        "- verdict \"none\": no candidate does this case.\n"
        "For verified/partial, copy into \"assertion\" ONE line exactly as written in that test's code that "
        "checks the expected result (an expect/assert/should line, or a Then step). Say in \"missing\" what "
        "the test does not do or check (empty if nothing). Set \"end_to_end\" false if the test stubs the "
        "backend, mocks the system under test, or never talks to the running app.\n\n"
        f"INPUT:\n{json.dumps({'items': items}, ensure_ascii=False)}\n\n"
        'Return JSON: {"decisions":[{"case_id":"...","match_id":"<candidate id or null>",'
        '"verdict":"verified|partial|none","assertion":"<exact line or empty>",'
        '"missing":"<short>","end_to_end":true,"rationale":"<one sentence>"}]}'
    )


def ground_decision(decision: dict, cands: list[dict]) -> dict:
    """Check the reviewer's verdict against the code and turn it into a status.

    Returns {"status", "match" (the test or None), "verdict", "evidence", "missing",
    "rationale", "needs_review"}.
    """
    by_id = {c["id"]: c for c in cands}
    verdict = str(decision.get("verdict") or "none").lower()
    test = by_id.get(decision.get("match_id"))
    if verdict not in ("verified", "partial") or not test:
        return {"status": "missing", "match": None, "verdict": "none", "evidence": "",
                "missing": "", "rationale": str(decision.get("rationale") or "")[:300], "needs_review": False}
    assertion = str(decision.get("assertion") or "").strip()
    grounded = bool(assertion) and _norm(assertion) in _norm(test.get("body")) and bool(_ASSERTION.search(assertion))
    needs_review = False
    rationale = str(decision.get("rationale") or "")[:300]
    if verdict == "verified" and not grounded:
        verdict, needs_review = "partial", True
        rationale = ("The reviewer's quoted check was not found in the test's code, so this is not "
                     "counted as verified. " + rationale)[:300]
    status = "covered" if verdict == "verified" else "partial"
    if not can_cover(test) or decision.get("end_to_end") is False:
        status = "not_e2e"
        if test.get("level") == LEVEL_E2E and decision.get("end_to_end") is False:
            rationale = ("Not end to end: the reviewer found the backend stubbed or the system mocked. "
                         + rationale)[:300]
        elif test.get("level") == LEVEL_E2E and not test.get("asserts"):
            rationale = ("The test has no assertion, so it cannot verify the expected result. " + rationale)[:300]
    return {"status": status, "match": test, "verdict": verdict,
            "evidence": assertion if grounded else "", "missing": str(decision.get("missing") or "")[:300],
            "rationale": rationale, "needs_review": needs_review}


def verify_cases(llm, cases: list[dict], tests: list[dict], top_k: int = 4, progress_fn=None) -> list[dict]:
    """For each case, the grounded result: [{"case_id", "status", "match", "verdict", "evidence",
    "missing", "rationale", "needs_review", "candidates"}], aligned with `cases`."""
    index = build_index(tests)
    batch_size, per_body = body_budget(llm, top_k)
    results: dict[str, dict] = {}
    pending = []
    for c in cases:
        cands = candidates(c, tests, index, top_k=top_k)
        if not cands:
            results[c["id"]] = {"case_id": c["id"], "status": "missing", "match": None, "verdict": "none",
                                "evidence": "", "missing": "", "needs_review": False, "candidates": [],
                                "rationale": "No automated test's code does anything like this case."}
        else:
            pending.append((c, cands))
    done = len(results)
    if progress_fn:
        progress_fn(done, len(cases))
    for start in range(0, len(pending), batch_size):
        chunk = pending[start:start + batch_size]
        items = [{
            "case_id": c["id"],
            "case": {"title": c.get("title", ""), "steps": (c.get("steps") or [])[:12],
                     "expected_result": (c.get("metadata") or {}).get("expected_result") or ""},
            "candidates": [{"id": t["id"], "name": t.get("title", ""), "suite": t.get("suite", ""),
                            "framework": t.get("framework", ""), "kind": t.get("level", ""),
                            "file": t.get("file_path", ""), "code": (t.get("body") or "")[:per_body]}
                           for t in cands],
        } for c, cands in chunk]
        try:
            data = llm.chat_json(_SYS, _prompt(items), temperature=0.0, max_tokens=600 * len(chunk) + 400)
            decisions = {d.get("case_id"): d for d in (data.get("decisions") or []) if isinstance(d, dict)}
            failed = None
        except Exception as e:  # noqa: BLE001
            decisions, failed = {}, str(e)[:200]
        for c, cands in chunk:
            if failed is not None:
                results[c["id"]] = {"case_id": c["id"], "status": "unverified", "match": cands[0],
                                    "verdict": "none", "evidence": "", "missing": "", "needs_review": True,
                                    "candidates": cands,
                                    "rationale": f"Could not check the tests' code ({failed}). Not counted."}
                continue
            g = ground_decision(decisions.get(c["id"]) or {}, cands)
            results[c["id"]] = {"case_id": c["id"], "candidates": cands, **g}
        done += len(chunk)
        if progress_fn:
            progress_fn(done, len(cases))
    return [results[c["id"]] for c in cases]


def summarize(results: list[dict]) -> dict:
    n = Counter(r["status"] for r in results)
    total = len(results)
    return {"total_generated": total, "covered_count": n["covered"], "partial_count": n["partial"],
            "not_e2e_count": n["not_e2e"], "unverified_count": n["unverified"], "missing_count": n["missing"],
            "coverage_pct": round(100 * n["covered"] / total, 1) if total else 0.0}
