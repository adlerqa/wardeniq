import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// Regression tests for adlerqa/wardeniq#170 ("Test case list is empty right
// after generation until you click Apply filters").
//
// Root cause: loadCases() is fired from several places that can overlap —
// navigateTo("cases") runs initCases() fire-and-forget, openFeatureTestCases()
// awaits a second initCases() and then calls loadCases() again with the
// feature filter. Each call reads the filter DOM at call time and paints
// whenever its fetch resolves, so a stale in-flight response (e.g. one
// captured with a leftover search string or a previous feature) can resolve
// last and overwrite the fresh list with "0 matching test cases". Clicking
// "Apply filters" re-runs loadCases() with the current DOM values, which is
// why it "fixes" the view.
//
// The fix is a request sequence guard in loadCases(): a response is painted
// only if no newer loadCases() call has started since. These tests execute
// the real loadCases slice from 04-test-cases.js with stubbed DOM/API,
// following the pattern of the other compat controller tests.
// WQ_CONTROLLER_SRC overrides the controller path so the same tests can
// run against pristine code for a fail-before check.
const controllerPath =
  process.env.WQ_CONTROLLER_SRC ||
  new URL("../src/compat/runtime/controllers/04-test-cases.js", import.meta.url);
const source = readFileSync(controllerPath, "utf8");
const loadCasesSrc = source.slice(
  source.indexOf("async function loadCases()"),
  source.indexOf("const RESULT_LABELS = {"),
);

function harness() {
  const nodes = new Map();
  const node = (selector) => {
    if (!nodes.has(selector)) {
      nodes.set(selector, {
        value: "",
        innerHTML: "",
        textContent: "",
        selectedOptions: [{ textContent: "" }],
        onclick: null,
        disabled: false,
      });
    }
    return nodes.get(selector);
  };
  // Default filter DOM: everything unfiltered, lifecycle "active".
  node("#tc-proj").selectedOptions = [{ textContent: "All projects" }];
  node("#tc-feat").selectedOptions = [{ textContent: "All features" }];
  node("#tc-status").value = "active";
  const pending = [];
  const sandbox = {
    $: (selector) => node(selector),
    api: (url) =>
      new Promise((resolve) => pending.push({ url, resolve })),
    // vm contexts do not inherit Node's WHATWG globals.
    URLSearchParams,
    esc: (s) => String(s ?? ""),
    typeLabel: (v) => v,
    caseListHeader: () => "",
    testcaseRow: (c) => `<div class="testcase-item">${c.id}</div>`,
    updateCaseSelection: () => {},
    skIn: () => {},
    skeleton: { rows: () => "" },
    tcPage: 0,
    tcLoadSeq: 0,
  };
  const context = vm.createContext(sandbox);
  vm.runInContext(loadCasesSrc, context);
  return {
    context,
    setFilters: ({ proj = "", feat = "", featLabel = "All features", q = "" }) => {
      node("#tc-proj").value = proj;
      node("#tc-feat").value = feat;
      node("#tc-feat").selectedOptions = [{ textContent: featLabel }];
      node("#tc-q").value = q;
    },
    loadCases: () => context.loadCases(),
    pendingCount: () => pending.length,
    pendingUrls: () => pending.map((p) => p.url),
    resolveOldest: (body) => pending.shift().resolve(body),
    resolveNewest: (body) => pending.pop().resolve(body),
    summary: () => node("#tc-summary").textContent,
    listHtml: () => node("#tc-list").innerHTML,
  };
}

const THREE_CASES = {
  total: 3,
  items: [{ id: "c1" }, { id: "c2" }, { id: "c3" }],
};
const NO_CASES = { total: 0, items: [] };

test("stale loadCases response arriving last must not overwrite the fresh list", async () => {
  const h = harness();
  // First call captures stale filters (a leftover search from earlier use).
  h.setFilters({ q: "zzz-no-match" });
  const pStale = h.loadCases();
  assert.equal(h.pendingCount(), 1);
  assert.match(h.pendingUrls()[0], /q=zzz-no-match/);
  // Second call captures the correct filters for the just-generated feature.
  h.setFilters({ feat: "feat-new", featLabel: "New feature" });
  const pFresh = h.loadCases();
  assert.equal(h.pendingCount(), 2);
  assert.match(h.pendingUrls()[1], /feature_id=feat-new/);
  // Fresh response arrives FIRST, stale response arrives LAST.
  h.resolveNewest(THREE_CASES);
  await pFresh;
  assert.equal(h.summary(), "3 matching test cases · New feature");
  assert.match(h.listHtml(), /testcase-item/);
  h.resolveOldest(NO_CASES);
  await pStale;
  // The stale response must be discarded, not painted.
  assert.equal(h.summary(), "3 matching test cases · New feature");
  assert.match(h.listHtml(), /testcase-item/);
});

test("a stale loadCases error arriving last must not overwrite the fresh list", async () => {
  const h = harness();
  h.setFilters({ q: "zzz-no-match" });
  const pStale = h.loadCases();
  h.setFilters({ feat: "feat-new", featLabel: "New feature" });
  const pFresh = h.loadCases();
  h.resolveNewest(THREE_CASES);
  await pFresh;
  assert.equal(h.summary(), "3 matching test cases · New feature");
  // Stale request fails after the fresh one painted: no error state.
  h.resolveOldest(Promise.reject(new Error("boom")));
  await pStale;
  assert.equal(h.summary(), "3 matching test cases · New feature");
  assert.match(h.listHtml(), /testcase-item/);
});
