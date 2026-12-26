"""Review fixes for code-based automation coverage (PR #357 review by puneetflynt).

Each test names the review finding it guards.
"""
import json
import time

import automation
import automation_verify as av
from test_automation_verify import _FakeLLM, _case, _tests


def _ok(it, quote):
    return {"case_id": it["case_id"], "match_id": it["candidates"][0]["id"], "verdict": "verified",
            "assertion": quote, "missing": "", "end_to_end": True, "rationale": "r"}


RESET_E2E = """
import { test, expect } from '@playwright/test';
test('user can reset password with a valid email', async ({ page }) => {
  await page.goto('/forgot');
  await page.getByLabel('Email').fill('ana@example.com');
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(page.getByText('Check your inbox')).toBeVisible();
});
"""
RESET_CASE = _case("c1", "Reset password with a valid email",
                   ["Open forgot password", "Enter email", "Send reset link"], "Check your inbox message shown")


# 1 -------------------------------------------------------------------------------------------
def test_stale_repo_cases_are_flagged_for_rescan_not_missing():
    old = {"id": "old:1", "title": "user can reset password with a valid email", "suite": "", "body": "",
           "level": "e2e", "asserts": True, "repo_full_name": "acme/e2e"}
    llm = _FakeLLM(lambda it: _ok(it, ""))
    [r] = av.verify_cases(llm, [RESET_CASE], [old])
    assert r["status"] == "unverified" and "acme/e2e" in r["rationale"] and "Rescan" in r["rationale"]
    assert llm.calls == [], "code that was never read is never sent for review"
    assert av.stale_repos([old]) == ["acme/e2e"]


# 2 -------------------------------------------------------------------------------------------
def test_review_runs_without_retries_and_stops_at_the_deadline():
    tests = _tests("e2e/reset.spec.ts", RESET_E2E)
    seen = {}

    class LLM(_FakeLLM):
        def chat_json(self, system, user, **kw):
            seen.update(kw)
            return super().chat_json(system, user, **kw)
    llm = LLM(lambda it: _ok(it, "await expect(page.getByText('Check your inbox')).toBeVisible();"))
    av.verify_cases(llm, [RESET_CASE], tests)
    assert seen["retries"] == 0 and seen["timeout_seconds"] > 0
    llm2 = LLM(lambda it: _ok(it, "x"))
    [r] = av.verify_cases(llm2, [RESET_CASE], tests, deadline=time.monotonic() - 1)
    assert r["status"] == "unverified" and "time budget" in r["rationale"] and llm2.calls == []


# 3 -------------------------------------------------------------------------------------------
def test_malformed_match_id_affects_only_its_own_case():
    tests = _tests("e2e/reset.spec.ts", RESET_E2E)
    other = _case("c2", "Reset password with a valid email again", ["Send reset link"], "Check your inbox")

    def decide(it):
        d = _ok(it, "await expect(page.getByText('Check your inbox')).toBeVisible();")
        if it["case_id"] == "c1":
            d["match_id"] = {"id": d["match_id"]}
        return d
    r1, r2 = av.verify_cases(_FakeLLM(decide), [RESET_CASE, other], tests)
    assert r1["status"] == "missing"
    assert r2["status"] == "covered"
    assert av.ground_decision({"match_id": [tests[0]["id"]], "verdict": "verified",
                               "assertion": "await expect(page.getByText('Check your inbox')).toBeVisible();"},
                              tests, RESET_CASE)["status"] == "covered"


# 4 -------------------------------------------------------------------------------------------
def test_a_bare_fragment_does_not_ground_a_verdict():
    tests = _tests("e2e/reset.spec.ts", RESET_E2E)
    for quote in ("expect(", "assert", "toBeVisible()"):
        g = av.ground_decision({"match_id": tests[0]["id"], "verdict": "verified", "assertion": quote},
                               tests, RESET_CASE)
        assert g["status"] == "partial" and g["needs_review"], quote


def test_a_whole_line_unrelated_to_the_case_does_not_ground():
    body = "test('t', async ({ page }) => {\n  await page.goto('/');\n  await expect(page).toHaveTitle('Acme Store');\n});"
    t = {"id": "t1", "body": body, "level": "e2e", "asserts": True}
    g = av.ground_decision({"match_id": "t1", "verdict": "verified",
                            "assertion": "await expect(page).toHaveTitle('Acme Store');"}, [t], RESET_CASE)
    assert g["status"] == "partial"


# 5 -------------------------------------------------------------------------------------------
def test_quote_in_jsx_text_or_regex_does_not_swallow_the_next_test():
    src = """
import { test, expect } from '@playwright/test';
test('login shows a welcome', async ({ page }) => {
  await page.goto('/login');
  await expect(page.getByText(/can't sign in/)).toBeHidden();
  const tip = <p>Don't share your password</p>;
});
test('reset password sends the link', async ({ page }) => {
  await expect(page.getByText('Check your inbox')).toBeVisible();
});
"""
    login, reset = automation.extract_tests("e2e/a.spec.tsx", src, "Playwright")
    assert "Check your inbox" not in login["body"]
    assert "Check your inbox" in reset["body"]


# 6 -------------------------------------------------------------------------------------------
def test_a_stub_in_one_test_does_not_demote_the_rest_of_the_file():
    src = """
import { test, expect } from '@playwright/test';
test('user saves the profile', async ({ page }) => {
  await page.goto('/profile');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('Saved')).toBeVisible();
});
test('shows error on 500', async ({ page }) => {
  await page.route('**/api/profile', r => r.fulfill({ status: 500 }));
  await page.goto('/profile');
  await expect(page.getByText('Something went wrong')).toBeVisible();
});
"""
    saves, err = _tests("e2e/profile.spec.ts", src)
    assert saves["level"] == "e2e"
    assert err["level"] == "integration"


def test_a_stub_in_shared_setup_still_applies_to_every_test():
    src = """
import { test, expect } from '@playwright/test';
test.beforeEach(async ({ page }) => { await page.route('**/api/**', r => r.fulfill({ body: '{}' })); });
test('user saves the profile', async ({ page }) => {
  await page.goto('/profile');
  await expect(page.getByText('Saved')).toBeVisible();
});
"""
    [t] = _tests("e2e/profile.spec.ts", src)
    assert t["level"] == "integration"


# 7 -------------------------------------------------------------------------------------------
def test_page_object_and_custom_command_checks_count_as_assertions():
    src = """
import { test } from '@playwright/test';
test('user resets password', async ({ page }) => {
  await resetPage.open(page);
  await resetPage.submit('ana@example.com');
  await resetPage.expectConfirmation();
});
"""
    [t] = _tests("e2e/reset.spec.ts", src)
    assert t["level"] == "e2e" and t["asserts"]
    cy = "describe('s', () => { it('saves', () => { cy.visit('/'); cy.get('#save').click(); cy.checkToast('Saved'); }); });"
    [c] = _tests("cypress/e2e/save.cy.js", cy)
    assert c["asserts"]


# 8 -------------------------------------------------------------------------------------------
def test_fixture_http_client_is_an_api_call():
    src = """
def test_create_order(api_client):
    r = api_client.post('/api/orders', json={'sku': 'A1'})
    assert r.status_code == 201
"""
    fw = automation.detect_framework("tests/test_orders.py", src)
    [t] = automation.extract_tests("tests/test_orders.py", src, fw)
    shared = automation.file_context(src, [t])
    live = av.classify_test({**t, "framework": fw}, shared,
                            "import httpx\n@pytest.fixture\ndef api_client():\n    return httpx.Client(base_url=STAGING)")
    assert live["level"] == "e2e"
    in_proc = av.classify_test({**t, "framework": fw}, shared,
                               "from fastapi.testclient import TestClient\n@pytest.fixture\ndef api_client():\n"
                               "    return TestClient(app)")
    assert in_proc["level"] == "integration"


# 9 -------------------------------------------------------------------------------------------
def test_a_long_tests_final_assertion_reaches_the_reviewer():
    setup = "\n".join(f"  await page.getByLabel('Field {i}').fill('value number {i}');" for i in range(120))
    body = f"test('checkout', async ({{ page }}) => {{\n{setup}\n  await expect(page.getByText('Order confirmed')).toBeVisible();\n}});"
    clipped = av._clip(body, 2000)
    assert len(clipped) <= 2040
    assert "Order confirmed" in clipped


# 10 ------------------------------------------------------------------------------------------
def test_pytest_body_with_column0_string_keeps_its_asserts_and_class_skips():
    src = '''
import requests

def test_report_endpoint():
    sql = """
SELECT *
FROM orders
"""
    resp = requests.post(BASE + "/report", json={"q": sql})
    assert resp.status_code == 200

@pytest.mark.skip(reason="later")
class TestLater:
    def test_inside(self):
        assert requests.get(BASE).ok
'''
    report, inside = automation.extract_tests("tests/test_r.py", src, "Pytest")
    assert "assert resp.status_code == 200" in report["body"]
    assert inside["skipped"] and inside["suite"] == "TestLater"
    mod = "import pytest\npytestmark = pytest.mark.skip('x')\n\ndef test_alpha_case():\n    assert True\n"
    [a] = automation.extract_tests("tests/test_m.py", mod, "Pytest")
    assert a["skipped"]


# 11 ------------------------------------------------------------------------------------------
def test_postman_check_with_quotes_grounds():
    coll = {"info": {"name": "c"}, "item": [{
        "name": "Get user Ana", "request": {"method": "GET", "url": {"raw": "{{base}}/users/1"}},
        "event": [{"listen": "test", "script": {"exec": [
            "pm.test('name', () => {", "  pm.expect(pm.response.json().name).to.eql(\"Ana\");", "});"]}}]}]}
    [t] = automation.extract_tests("tests/api.postman_collection.json", json.dumps(coll), "JSON")
    assert 'to.eql("Ana")' in t["body"]
    t = {**t, "id": "p1", "level": "e2e", "asserts": True}
    case = _case("c", "Get user returns Ana", ["GET user 1"], "name is Ana")
    g = av.ground_decision({"match_id": "p1", "verdict": "verified",
                            "assertion": 'pm.expect(pm.response.json().name).to.eql("Ana");'}, [t], case)
    assert g["status"] == "covered"


# 12 ------------------------------------------------------------------------------------------
def test_cypress_component_test_and_mocked_page_are_not_e2e():
    ct = "import SaveButton from './SaveButton';\ndescribe('b', () => { it('saves', () => { cy.mount(<SaveButton/>); cy.get('button').click(); cy.contains('Saved'); }); });"
    [c] = _tests("cypress/component/SaveButton.cy.jsx", ct)
    assert c["level"] == "unit"
    mocked = "def test_opens(mocker):\n    page = mocker.MagicMock()\n    page.goto('/x')\n    assert page.goto.called\n"
    [m] = _tests("tests/test_ui.py", mocked)
    assert m["level"] != "e2e"


# 13 ------------------------------------------------------------------------------------------
def test_junit_disabled_with_semicolon_and_junit5_annotations():
    src = """
class CheckoutIT {
  @Disabled("broken; fix later")
  @Test
  void paysByCard() { assertEquals(200, given().post("/pay").statusCode()); }

  @ParameterizedTest
  @ValueSource(strings = {"a", "b"})
  void acceptsCodes(String code) { assertTrue(given().get("/c/" + code).statusCode() == 200); }

  @Test
  public String returnsName() { assertEquals("x", "x"); return "x"; }
}
"""
    tests = automation.extract_tests("src/test/java/CheckoutIT.java", src, "JUnit / TestNG")
    by = {t["title"]: t for t in tests}
    assert by["pays By Card"]["skipped"]
    assert "accepts Codes" in by and not by["accepts Codes"]["skipped"]
    disabled_class = "@Disabled\nclass X {\n  @Test\n  void runs() { assertTrue(true); }\n}\n"
    [x] = automation.extract_tests("src/test/java/X.java", disabled_class, "JUnit / TestNG")
    assert x["skipped"]


# 6/8: shared set-up counts only when the test uses it ----------------------------------------
def _levels(path, src, fw):
    found = automation.extract_tests(path, src, fw)
    shared = automation.file_context(src, found)
    return [av.classify_test({**t, "framework": fw, "file_path": path}, shared)["level"] for t in found]


def test_a_helper_or_fixture_the_test_uses_makes_its_http_call():
    helper = ("import requests\n\ndef _get(path):\n    return requests.get(BASE + path)\n\n"
              "def test_health_ok():\n    assert _get('/health').status_code == 200\n")
    assert _levels("tests/test_h.py", helper, "Pytest") == ["e2e"]
    fixture = ("import requests\n@pytest.fixture\ndef order():\n    return requests.post(BASE + '/o').json()\n\n"
               "def test_order_shows(order):\n    assert order['id']\n\n"
               "def test_parses_dates():\n    assert parse('x') == 1\n")
    assert _levels("tests/test_f.py", fixture, "Pytest") == ["e2e", "unit"]


def test_a_bare_mention_of_an_http_client_is_not_an_api_test():
    src = ('"""No network: httpx.get is faked."""\nimport httpx\n\n@pytest.fixture\ndef client():\n'
           '    return object()\n\ndef test_parses_heading():\n    assert to_text({"type": "heading"}) == "x"\n')
    assert _levels("tests/test_p.py", src, "Pytest") == ["unit"]


def test_route_definitions_are_not_api_calls():
    src = ('from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.post("/x")\ndef handler():\n'
           '    return {}\n\ndef test_handler_returns_empty():\n    assert handler() == {}\n')
    assert _levels("tests/test_r.py", src, "Pytest") == ["unit"]
