import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// The Mind Map's headline must use the Dashboard's definition (the average of each
// feature's own %), and a feature the code review hasn't read must be drawn once.
const source = readFileSync(
  new URL("../src/compat/runtime/controllers/09-mind-map-and-jobs.js", import.meta.url),
  "utf8",
);

function load() {
  const esc = (s) => String(s ?? "");
  const node = () => ({ innerHTML: "", value: "", hidden: false, textContent: "" });
  const context = vm.createContext({
    $: node, api: async () => ({}), currentProject: "p", esc, escAttr: esc,
    repoKindClass: () => "github", repoKindLabel: () => "GitHub",
    repoAnalysisDefaultChecked: () => true, typeLabel: () => "Feature", skIn: () => {},
    skeleton: { rows: () => "" }, toast: () => {}, watchJob: () => {},
    document: { addEventListener: () => {}, querySelector: node, querySelectorAll: () => [],
      createElement: () => ({ style: {}, appendChild: () => {} }), body: { appendChild: () => {} } },
    window: {},
  });
  vm.runInContext(source, context);
  return context;
}

const feature = (id, total, covered, repos = []) => ({
  feature_id: id, feature: id, version: 1, repos, cases: [], counts: {},
  combined: { total, covered, partial: 0, pct: Math.round((1000 * covered) / total) / 10 },
});

test("the hub % is the average of the features' own %, not weighted by size", () => {
  const ctx = load();
  // 10% of 100 cases and 50% of 10 cases: the case-weighted figure would be 13.6%.
  const m = ctx.mmModel({ repos: ["acme/app"], features: [feature("big", 100, 10), feature("small", 10, 5)] });
  assert.equal(ctx.mmHubPct(m), 30);
});

test("an unreviewed feature is drawn under one repo, not once per repo", () => {
  const ctx = load();
  const m = ctx.mmModel({
    repos: ["acme/api", "acme/web", "acme/worker"],
    features: [feature("reviewed", 10, 5, ["acme/web"]), feature("not-yet", 10, 1)],
  });
  const placements = [...m.groups.values()].flat().filter((f) => f.id === "not-yet");
  assert.equal(placements.length, 1);
  assert.deepEqual([...m.repos].sort(), ["acme/api", "acme/web"]);
  assert.ok(!m.repos.includes("(no repository)"));
});

test("the header bar says it counts cases while the % is the feature average", () => {
  const ctx = load();
  const bar = ctx.mmBar({ covered: 1, partial: 0, uncovered: 9 }, 10, " test cases. The bar counts cases");
  assert.match(bar, /title="1 covered · 0 partial · 9 uncovered test cases\. The bar counts cases/);
});
