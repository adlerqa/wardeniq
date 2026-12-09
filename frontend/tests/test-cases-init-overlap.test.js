import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// Regression test for adlerqa/wardeniq#170, follow-up from PR #328 review.
//
// navigateTo("cases") starts initCases() without awaiting it, then
// openFeatureTestCases() awaits a second initCases() and sets the project
// and feature filters. Each initCases() run calls loadProjects() and
// fillFeatFilter(), which rewrite the filter selects. When the first run
// finishes last it resets the filters to "All projects" / "All features",
// so the page lands unfiltered even though the chips were set for a
// feature. The fix shares one in-flight initCases() run: overlapping
// callers await the same promise and the body executes once.
//
// These tests execute the real initCases slice from 04-test-cases.js with
// stubbed DOM/API, following the pattern of the other compat controller
// tests. WQ_CONTROLLER_SRC overrides the controller path so the same
// tests can run against pristine code for a fail-before check.
const controllerPath =
  process.env.WQ_CONTROLLER_SRC ||
  new URL("../src/compat/runtime/controllers/04-test-cases.js", import.meta.url);
const source = readFileSync(controllerPath, "utf8");
const initCasesSrc = source.slice(
  0,
  source.indexOf("async function fillFeatFilter()"),
);

function harness() {
  const nodes = new Map();
  const node = (selector) => {
    if (!nodes.has(selector)) {
      nodes.set(selector, { value: "", innerHTML: "", textContent: "" });
    }
    return nodes.get(selector);
  };
  const calls = { loadProjects: 0, api: [], fillFeatFilter: 0, loadCases: 0 };
  let releaseLoadProjects;
  const sandbox = {
    $: (selector) => node(selector),
    esc: (s) => String(s ?? ""),
    loadProjects: () => {
      calls.loadProjects += 1;
      return new Promise((resolve) => {
        releaseLoadProjects = resolve;
      });
    },
    api: async (url) => {
      calls.api.push(url);
      return { tags: [] };
    },
    fillFeatFilter: async () => {
      calls.fillFeatFilter += 1;
    },
    loadCases: () => {
      calls.loadCases += 1;
    },
  };
  const context = vm.createContext(sandbox);
  vm.runInContext(initCasesSrc, context);
  return {
    calls,
    initCases: () => context.initCases(),
    releaseLoadProjects: () => releaseLoadProjects(),
  };
}

test("two overlapping initCases() calls run the body once", async () => {
  const h = harness();
  // First call is the fire-and-forget one from navigateTo("cases"); the
  // second is awaited by openFeatureTestCases() before it sets filters.
  const pFirst = h.initCases();
  const pSecond = h.initCases();
  assert.equal(h.calls.loadProjects, 1);
  h.releaseLoadProjects();
  await Promise.all([pFirst, pSecond]);
  assert.equal(h.calls.loadProjects, 1);
  assert.deepEqual(h.calls.api, ["/api/tags"]);
  assert.equal(h.calls.fillFeatFilter, 1);
  assert.equal(h.calls.loadCases, 1);
  // Once the shared run settles, a later call starts a fresh run.
  const pThird = h.initCases();
  assert.equal(h.calls.loadProjects, 2);
  h.releaseLoadProjects();
  await pThird;
  assert.equal(h.calls.fillFeatFilter, 2);
  assert.equal(h.calls.loadCases, 2);
});
