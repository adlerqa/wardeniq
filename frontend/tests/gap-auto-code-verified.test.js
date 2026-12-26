import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// Automation coverage is judged from each test's code (app/automation_verify.py). The view
// must count only "covered" (verified end to end), show partial / not-end-to-end / no-test
// apart, quote the check found in the test, and escape everything it prints.

const controllers = (name) =>
  readFileSync(new URL(`../src/compat/runtime/controllers/${name}`, import.meta.url), "utf8");
const coreSource = controllers("00-core.js");
const escSource = coreSource.slice(
  coreSource.indexOf("const esc = (s) =>"),
  coreSource.indexOf("const escAttr = esc;") + "const escAttr = esc;".length,
);
const source = controllers("13-gap-analysis.js");

function harness(api) {
  const nodes = new Map();
  const $ = (selector) => {
    if (!nodes.has(selector)) {
      nodes.set(selector, {
        style: {}, innerHTML: "", textContent: "", dataset: {}, onclick: null,
        addEventListener() {}, classList: { add() {}, remove() {}, toggle() {} },
      });
    }
    return nodes.get(selector);
  };
  const context = vm.createContext({
    $, window: {}, document: { querySelectorAll: () => [], getElementById: () => null },
    api, skIn: (sel, html) => { $(sel).innerHTML = html; },
    skeleton: { rows: () => "", block: () => "" },
    currentFeature: "f1", currentProject: "p1", toast() {}, uiPrompt: async () => null,
    prioBadge: () => "", stepsHtml: () => "",
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {}, console,
  });
  vm.runInContext(escSource, context);
  vm.runInContext(source, context);
  return { $, context };
}

const match = (over = {}) => ({
  id: "t1", title: "resets the password", suite: "Reset", file_path: "e2e/reset.spec.ts",
  framework: "Playwright", level: "e2e", level_reason: "drives the running app in a browser",
  evidence: "", missing: "", rationale: "", needs_review: false, file_url: "", repo_full_name: "acme/tests",
  ...over,
});

const snapshot = {
  method: "code", total_generated: 4, covered_count: 1, partial_count: 1, not_e2e_count: 1,
  unverified_count: 0, missing_count: 1, coverage_pct: 25, scanned_repo_full_name: "acme/tests",
  test_repos: [{ id: "r1", full_name: "acme/tests", scan_status: "done" }],
  items: [
    { generated_id: "c1", generated_title: "Reset with a valid email", generated_type: "e2e", status: "covered",
      match: match({ evidence: "await expect(page.getByText('<b>Check</b>')).toBeVisible();" }) },
    { generated_id: "c2", generated_title: "Reset link expires", generated_type: "e2e", status: "partial",
      match: match({ missing: "never waits for the link to expire" }) },
    { generated_id: "c3", generated_title: "Reset sends an email", generated_type: "e2e", status: "not_e2e",
      match: match({ level: "unit", level_reason: "tests code in isolation with mocks" }) },
    { generated_id: "c4", generated_title: "Admin deletes a user", generated_type: "e2e", status: "missing",
      reason: "No automated test's code does anything like this case.", match: null },
  ],
};

test("only verified-end-to-end cases count; the others are shown apart and labelled", async () => {
  const h = harness(async () => snapshot);
  await h.context.loadGapAuto();
  assert.equal(h.$("#gap-auto-pct").textContent, "25%");
  assert.equal(h.$("#gap-auto-covered").textContent, 1);
  assert.equal(h.$("#gap-auto-partly").textContent, 2);
  assert.equal(h.$("#gap-auto-missing").textContent, 1);
  assert.match(h.$("#gap-auto-summary").textContent, /1\/4 verified end to end/);
  const html = h.$("#gap-auto-items").innerHTML;
  for (const head of ["VERIFIED END TO END (1)", "PARTLY VERIFIED (1)", "TESTED, BUT NOT END TO END (1)", "NO TEST (1)"]) {
    assert.ok(html.includes(head), head);
  }
  assert.ok(html.includes("never waits for the link to expire"));
  assert.ok(html.includes("tests code in isolation with mocks"));
  assert.ok(html.includes("No automated test&#39;s code") || html.includes("No automated test's code"));
});

test("the quoted check is escaped, not injected as HTML", async () => {
  const h = harness(async () => snapshot);
  await h.context.loadGapAuto();
  const html = h.$("#gap-auto-items").innerHTML;
  assert.ok(!html.includes("<b>Check</b>"));
  assert.ok(html.includes("&lt;b&gt;Check&lt;/b&gt;"));
});

test("an older name-only scan says so and asks for a rescan", async () => {
  const old = { ...snapshot, method: undefined, items: [{ ...snapshot.items[0] }] };
  const h = harness(async () => old);
  await h.context.loadGapAuto();
  assert.match(h.$("#gap-auto-summary").textContent, /test name only.*rescan/);
});
