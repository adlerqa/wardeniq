"""Automation coverage reads the tests' code (app/automation.py extract + app/automation_verify.py).

A case counts as automated only when an END-TO-END test performs its steps and asserts its
expected result, shown by an assertion line found in the test's own code. A similar test
name is never enough (the old matcher counted "login with valid credentials" as covering
"reset password with a valid email").
"""
import automation
import automation_verify as av

PLAYWRIGHT = """
import { test, expect } from '@playwright/test';

test.describe('Password reset', () => {
  test.beforeEach(async ({ page }) => { await page.goto('/login'); });

  test('user can reset password with a valid email', async ({ page }) => {
    await page.getByRole('link', { name: 'Forgot password?' }).click();
    await page.getByLabel('Email').fill('ana@example.com');
    await page.getByRole('button', { name: 'Send reset link' }).click();
    await expect(page.getByText('Check your inbox')).toBeVisible();
  });

  test.skip('reset link expires after an hour', async ({ page }) => {
    await expect(page.getByText('Link expired')).toBeVisible();
  });
});

test('user login with valid credentials', async ({ page }) => {
  await page.getByLabel('Email').fill('ana@example.com');
  await page.getByLabel('Password').fill('secret');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page).toHaveURL(/dashboard/);
});
"""

JEST_UNIT = """
import { resetPassword } from '../src/auth';
jest.mock('../src/mailer');

describe('resetPassword', () => {
  it('sends a reset email for a valid email', async () => {
    await resetPassword('ana@example.com');
    expect(mailer.send).toHaveBeenCalledWith(expect.objectContaining({ to: 'ana@example.com' }));
  });
});
"""

SUPERTEST = """
const request = require('supertest');
const app = require('../app');
it('POST /api/password-reset returns 202 for a valid email', async () => {
  const res = await request(app).post('/api/password-reset').send({ email: 'ana@example.com' });
  expect(res.status).toBe(202);
});
"""

PYTEST_API = '''
import requests
import pytest

BASE = "https://staging.example.com"


class TestPasswordReset:
    def test_reset_password_valid_email(self):
        r = requests.post(f"{BASE}/api/password-reset", json={"email": "ana@example.com"})
        assert r.status_code == 202

    @pytest.mark.skip(reason="flaky")
    def test_reset_password_unknown_email(self):
        r = requests.post(f"{BASE}/api/password-reset", json={"email": "nobody@example.com"})
        assert r.status_code == 404


def test_health():
    assert requests.get(f"{BASE}/healthz").ok
'''

CUCUMBER = """Feature: Password reset

  Scenario: Reset with a valid email
    Given I am on the login page
    When I ask for a reset link for "ana@example.com"
    Then I see "Check your inbox"

  @skip
  Scenario: Reset with an unknown email
    Given I am on the login page
    Then I see "No account"
"""

CYPRESS_STUBBED = """
describe('Checkout', () => {
  beforeEach(() => { cy.intercept('POST', '/api/orders', { statusCode: 201, body: { id: 1 } }); });
  it('places an order', () => {
    cy.visit('/cart');
    cy.get('[data-test=checkout]').click();
    cy.contains('Order placed');
  });
});
"""


def _tests(path, text):
    fw = automation.detect_framework(path, text)
    out = []
    found = automation.extract_tests(path, text, fw)
    shared = automation.file_context(text, found)      # as the scan worker does
    for i, t in enumerate(found):
        t = {**t, "framework": fw, "file_path": path, "id": f"{path}:{i}"}
        t.update(av.classify_test(t, shared))
        out.append(t)
    return out


def _case(cid, title, steps=(), expected=""):
    return {"id": cid, "title": title, "steps": list(steps), "metadata": {"expected_result": expected}}


class _FakeLLM:
    provider = "anthropic"

    def __init__(self, decide):
        self.decide, self.calls = decide, []

    def chat_json(self, system, user, **kw):
        self.calls.append(user)
        import json
        items = json.loads(user.split("INPUT:\n", 1)[1].rsplit("\n\nReturn JSON", 1)[0])["items"]
        return {"decisions": [self.decide(it) for it in items]}


# --- extraction -------------------------------------------------------------------------------

def test_js_tests_carry_their_code_and_suite_and_describe_is_not_a_test():
    tests = _tests("e2e/reset.spec.ts", PLAYWRIGHT)
    titles = [t["title"] for t in tests]
    assert "Password reset" not in titles, "a describe block is a suite, not a test"
    reset = next(t for t in tests if t["title"] == "user can reset password with a valid email")
    assert reset["suite"] == "Password reset"
    assert "Send reset link" in reset["body"] and "Check your inbox" in reset["body"]
    assert "Sign in" not in reset["body"], "the body stops at the end of its own test"
    assert next(t for t in tests if t["title"].startswith("reset link expires"))["skipped"] is True
    assert reset["skipped"] is False


def test_pytest_tests_carry_their_code_class_and_skip_marker():
    tests = _tests("tests/test_reset.py", PYTEST_API)
    by = {t["title"]: t for t in tests}
    valid = by["reset password valid email"]
    assert valid["suite"] == "TestPasswordReset"
    assert "status_code == 202" in valid["body"] and "nobody@" not in valid["body"]
    assert by["reset password unknown email"]["skipped"] is True
    assert "healthz" in by["health"]["body"]


def test_cucumber_scenarios_carry_their_steps_and_tags():
    tests = _tests("features/reset.feature", CUCUMBER)
    valid = next(t for t in tests if t["title"] == "Reset with a valid email")
    assert 'Then I see "Check your inbox"' in valid["body"] and "No account" not in valid["body"]
    assert next(t for t in tests if t["title"] == "Reset with an unknown email")["skipped"] is True


def test_junit_tests_carry_their_code():
    java = """
public class ResetTest {
    @Test
    @DisplayName("reset with a valid email")
    public void resetValid() {
        given().body("{}").when().post("/api/password-reset").then().statusCode(202);
    }
    @Disabled @Test
    void resetUnknown() { assertEquals(404, call()); }
}
"""
    tests = _tests("src/test/java/ResetTest.java", java)
    by = {t["title"]: t for t in tests}
    assert "statusCode(202)" in by["reset with a valid email"]["body"]
    assert by["reset with a valid email"]["level"] == "e2e"
    assert by["reset Unknown"]["skipped"] is True


# --- what kind of test ------------------------------------------------------------------------

def test_classification():
    pw = {t["title"]: t for t in _tests("e2e/reset.spec.ts", PLAYWRIGHT)}
    assert pw["user can reset password with a valid email"]["level"] == "e2e"
    assert pw["user can reset password with a valid email"]["asserts"] is True
    assert _tests("src/auth.test.js", JEST_UNIT)[0]["level"] == "unit"
    assert _tests("test/reset.test.js", SUPERTEST)[0]["level"] == "integration"
    assert _tests("tests/test_reset.py", PYTEST_API)[0]["level"] == "e2e"
    assert _tests("features/reset.feature", CUCUMBER)[0]["level"] == "e2e"
    stubbed = _tests("cypress/e2e/checkout.cy.js", CYPRESS_STUBBED)[0]
    assert stubbed["level"] == "integration", "a UI test with the backend stubbed is not end to end"
    md = automation.extract_tests("tests/cases.md", "# TC-1: Reset password with a valid email\n", "Markdown")
    assert av.classify_test({**md[0], "framework": "Markdown"})["level"] == "manual"


# --- verification -----------------------------------------------------------------------------

def _all_tests():
    return (_tests("e2e/reset.spec.ts", PLAYWRIGHT) + _tests("src/auth.test.js", JEST_UNIT)
            + _tests("test/reset.test.js", SUPERTEST))


def test_a_similar_name_is_not_enough():
    """The reviewer reads the code: the login test is offered for a reset case only if its
    code overlaps, and a 'none' verdict leaves the case missing."""
    tests = _all_tests()
    case = _case("c1", "Admin deletes a user account", ["Open users -> list shown", "Delete -> user gone"],
                 "The user no longer appears")
    llm = _FakeLLM(lambda it: {"case_id": it["case_id"], "match_id": None, "verdict": "none"})
    [r] = av.verify_cases(llm, [case], tests)
    assert r["status"] == "missing"
    assert llm.calls == [], "no test's code shares anything with the case: no LLM call at all"


def test_verified_e2e_with_grounded_assertion_is_covered():
    tests = _all_tests()
    reset = next(t for t in tests if t["title"] == "user can reset password with a valid email")
    case = _case("c1", "Reset password with a valid email",
                 ["Click Forgot password -> form opens", "Enter email and send -> confirmation"],
                 "A 'Check your inbox' message is shown")
    llm = _FakeLLM(lambda it: {"case_id": it["case_id"], "match_id": reset["id"], "verdict": "verified",
                               "assertion": "await expect(page.getByText('Check your inbox')).toBeVisible();",
                               "end_to_end": True, "missing": "", "rationale": "Fills the email and checks the message."})
    [r] = av.verify_cases(llm, [case], tests)
    assert r["status"] == "covered"
    assert r["match"]["id"] == reset["id"]
    assert "Check your inbox" in r["evidence"]
    sent = llm.calls[0]
    assert "Send reset link" in sent, "the reviewer is shown the test's code, not just its name"


def test_an_assertion_not_in_the_code_is_downgraded_to_partial():
    tests = _all_tests()
    reset = next(t for t in tests if t["title"] == "user can reset password with a valid email")
    case = _case("c1", "Reset password with a valid email", [], "An email is sent")
    llm = _FakeLLM(lambda it: {"case_id": it["case_id"], "match_id": reset["id"], "verdict": "verified",
                               "assertion": "expect(emailSent).toBe(true)", "end_to_end": True})
    [r] = av.verify_cases(llm, [case], tests)
    assert r["status"] == "partial" and r["needs_review"] is True
    assert r["evidence"] == ""


def test_unit_and_integration_tests_never_cover_a_case():
    tests = _tests("src/auth.test.js", JEST_UNIT) + _tests("test/reset.test.js", SUPERTEST)
    case = _case("c1", "Reset password with a valid email sends an email", [], "Reset email sent")
    pick = {"unit": tests[0], "integration": tests[1]}
    for level, t in pick.items():
        llm = _FakeLLM(lambda it, t=t: {"case_id": it["case_id"], "match_id": t["id"], "verdict": "verified",
                                        "assertion": t["body"].splitlines()[-2].strip(), "end_to_end": True})
        [r] = av.verify_cases(llm, [case], tests)
        assert r["status"] == "not_e2e", level


def test_reviewer_saying_not_end_to_end_wins():
    tests = _all_tests()
    reset = next(t for t in tests if t["title"] == "user can reset password with a valid email")
    case = _case("c1", "Reset password with a valid email", [], "Check your inbox")
    llm = _FakeLLM(lambda it: {"case_id": it["case_id"], "match_id": reset["id"], "verdict": "verified",
                               "assertion": "await expect(page.getByText('Check your inbox')).toBeVisible();",
                               "end_to_end": False})
    [r] = av.verify_cases(llm, [case], tests)
    assert r["status"] == "not_e2e"


def test_skipped_tests_are_never_candidates():
    tests = _tests("e2e/reset.spec.ts", PLAYWRIGHT)
    skipped = next(t for t in tests if t["skipped"])
    idx = av.build_index(tests)
    cands = av.candidates(_case("c1", "Reset link expires after an hour", [], "Link expired"), tests, idx)
    assert skipped["id"] not in [c["id"] for c in cands]


def test_llm_failure_counts_nothing():
    tests = _all_tests()

    class Broken:
        provider = "anthropic"

        def chat_json(self, *a, **k):
            raise RuntimeError("timeout")
    [r] = av.verify_cases(Broken(), [_case("c1", "Reset password with a valid email", [], "Check your inbox")], tests)
    assert r["status"] == "unverified"
    s = av.summarize([r])
    assert s["covered_count"] == 0 and s["unverified_count"] == 1 and s["coverage_pct"] == 0.0


def test_summary():
    rs = [{"status": s} for s in ("covered", "covered", "partial", "not_e2e", "missing")]
    s = av.summarize(rs)
    assert s == {"total_generated": 5, "covered_count": 2, "partial_count": 1, "not_e2e_count": 1,
                 "unverified_count": 0, "missing_count": 1, "coverage_pct": 40.0}
