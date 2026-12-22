import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// The New feature page: source cards open their panels, the side list shows only the
// ticked sources, and reopening the page starts clean. Runs the real controller code.

const read = (name) =>
  readFileSync(new URL(`../src/compat/runtime/controllers/${name}`, import.meta.url), "utf8");
const core = read("00-core.js");
const escSource = core.slice(
  core.indexOf("const esc = (s) =>"),
  core.indexOf("const escAttr = esc;") + "const escAttr = esc;".length,
);
const source = read("03-features-and-usage.js").split("const FOCUS_TYPES")[0];

function harness() {
  const nodes = new Map();
  const $ = (selector) => {
    if (!nodes.has(selector)) {
      nodes.set(selector, {
        hidden: false, checked: false, textContent: "", innerHTML: "", value: "", files: [],
        style: {}, addEventListener() {}, onclick: null, onchange: null,
      });
    }
    return nodes.get(selector);
  };
  const context = vm.createContext({
    $, window: {}, DataTransfer: class {},
    setTimeout: () => 0, clearTimeout() {},
    api: async () => ({}), currentProject: "p1", fmtUsd: String, updateBackbar() {},
    jiraPickedKeys: () => ["EC-34"],
    loadJiraPicker: async () => {},
  });
  vm.runInContext(escSource, context);
  vm.runInContext(source, context);
  return { $, context, summary: () => $("#fc-summary").innerHTML };
}

test("ticking a source card opens its panel and unticking closes it", () => {
  const h = harness();
  h.$("#fc-src-docs").checked = true;
  h.$("#fc-src-docs").onchange();
  assert.equal(h.$("#fc-panel-docs").hidden, false);
  h.$("#fc-src-docs").checked = false;
  h.$("#fc-src-docs").onchange();
  assert.equal(h.$("#fc-panel-docs").hidden, true);
});

test("with nothing ticked the list asks for a source", () => {
  const h = harness();
  h.context.renderFeatureSummary();
  assert.match(h.summary(), /Pick at least one source/);
});

test("tickets alone get the no-made-up-API note", () => {
  const h = harness();
  h.$("#f-jira-tickets").checked = true;
  h.context.renderFeatureSummary();
  assert.match(h.summary(), /<b>Jira tickets<\/b>EC-34/);
  assert.match(h.summary(), /Tickets only/);
});

test("a second source drops the note and lists what it holds", () => {
  const h = harness();
  h.$("#f-jira-tickets").checked = true;
  h.$("#fc-src-links").checked = true;
  h.$("#f-confluence").value = "https://a.example/wiki/1\nhttps://a.example/wiki/2";
  h.$("#f-text").value = "Some rules";
  h.context.renderFeatureSummary();
  assert.match(h.summary(), /2 Confluence link\(s\), pasted text/);
  assert.doesNotMatch(h.summary(), /Tickets only/);
});

test("an unticked source is not listed even if its fields still hold something", () => {
  const h = harness();
  h.$("#f-file").files = [{ name: "prd.pdf", size: 10 }];
  h.context.renderFeatureSummary();
  assert.doesNotMatch(h.summary(), /Documents/);
});

test("reopening the page unticks every source, hides the panels and goes back to step 1", async () => {
  const h = harness();
  ["#f-jira-tickets", "#fc-src-docs", "#fc-src-links", "#fc-src-sheet"].forEach((c) => (h.$(c).checked = true));
  h.$("#f-figma").value = "https://www.figma.com/design/x";
  h.context.showFeatureStep(2);
  await h.context.showFeatureCreate();
  for (const c of ["#f-jira-tickets", "#fc-src-docs", "#fc-src-links", "#fc-src-sheet"]) assert.equal(h.$(c).checked, false);
  for (const p of ["#fc-panel-jira", "#fc-panel-docs", "#fc-panel-links", "#fc-panel-sheet"]) assert.equal(h.$(p).hidden, true);
  assert.equal(h.$("#f-figma").value, "");
  assert.equal(h.$("#fc-step-sources").hidden, false);
  assert.equal(h.$("#fc-step-mix").hidden, true);
  assert.equal(h.$("#fc-step-1").ariaCurrent, "step");
});
