import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// The run view on the New feature page: five plain steps worked out from the job's log,
// and, for a Jira-only run, ticket lines with a test. Runs the real controller code.

const read = (name) =>
  readFileSync(new URL(`../src/compat/runtime/controllers/${name}`, import.meta.url), "utf8");
const core = read("00-core.js");
const escSource = core.slice(
  core.indexOf("const esc = (s) =>"),
  core.indexOf("const escAttr = esc;") + "const escAttr = esc;".length,
);
const features = read("03-features-and-usage.js");
const source = features.slice(
  features.indexOf("function filterSummaryLine"),
  features.indexOf("function watchGen("),
);

function harness() {
  const nodes = new Map();
  const $ = (selector) => {
    if (!nodes.has(selector)) {
      nodes.set(selector, { hidden: false, textContent: "", innerHTML: "", style: {} });
    }
    return nodes.get(selector);
  };
  const context = vm.createContext({ $ });
  vm.runInContext(escSource, context);
  vm.runInContext(source, context);
  return { $, context };
}

const log = (...stages) => stages.map((stage) => ({ stage }));

test("the step follows the latest stage the pipeline has logged", () => {
  const { context } = harness();
  assert.equal(context.runStepIndex({ logs: log("Fetching Jira tickets", "Indexing evidence") }), 0);
  assert.equal(context.runStepIndex({ logs: log("Indexing evidence", "Pass 0: extracting verbatim API specification") }), 1);
  assert.equal(context.runStepIndex({ logs: log("Pass 1: x", "DAG layer 2: generating E2E, edge, and business tests") }), 2);
  assert.equal(context.runStepIndex({ logs: log("DAG layer 1: x", "Tickets: 61 criteria read") }), 3);
  assert.equal(context.runStepIndex({ logs: log("Tickets: x", "Persisting normalized and deduplicated test cases") }), 4);
});

test("while running, the current step shows the live stage and nothing else is offered", () => {
  const h = harness();
  h.context.renderGenRun({ status: "running", stage: "DAG layer 1: generating API and UI tests",
    logs: log("Pass 0: x", "DAG layer 1: generating API and UI tests"), result: {} });
  const steps = h.$("#fc-run-steps").innerHTML;
  assert.match(steps, /<li class="done"><b>Understand the feature<\/b><\/li>/);
  assert.match(steps, /<li class="now"><b>Write test cases<\/b><span class="muted">DAG layer 1/);
  assert.match(steps, /<li class="todo"><b>Save and label/);
  assert.equal(h.$("#fc-open").hidden, true);
  assert.equal(h.$("#fc-again").hidden, true);
  assert.equal(h.$("#fc-coverage").hidden, true);
});

test("a finished Jira-only run shows lines with a test per ticket and quotes the open ones", () => {
  const h = harness();
  h.context.renderGenRun({ status: "done", logs: [], result: {
    cases_new: 51, cases_reused: 0,
    warnings: ["tickets: 1 criteria still have no test (EC-38#8).", "Figma skipped"],
    tickets: {
      repeats_dropped: 9, tests_added: 36, criteria_without_test: ["EC-38#8"],
      by_ticket: [{ key: "EC-34", lines: 13, with_test: 13 }, { key: "EC-38", lines: 10, with_test: 9 }],
      open_lines: [{ id: "EC-38#8", text: "After 5 failed attempts the card is blocked for <15> minutes." }],
    },
  } });
  const cov = h.$("#fc-coverage");
  assert.equal(cov.hidden, false);
  assert.match(cov.innerHTML, /<b>22<\/b> of 23/);
  assert.match(cov.innerHTML, /EC-38<\/span><span class="muted">9 of 10/);
  assert.match(cov.innerHTML, /1 line has no test yet/);
  assert.match(cov.innerHTML, /blocked for &lt;15&gt; minutes/);       // ticket text is escaped
  assert.match(cov.innerHTML, /9 repeated case\(s\) removed, 36 test\(s\) written/);
  assert.match(h.$("#fc-run-result").innerHTML, /51 new and 0 reused test cases saved/);
  assert.doesNotMatch(h.$("#fc-run-result").innerHTML, /criteria still have no test/); // the panel says it
  assert.match(h.$("#fc-run-result").innerHTML, /Figma skipped/);
  assert.equal(h.$("#fc-run-title").textContent, "Test cases are ready");
  assert.equal(h.$("#fc-open").hidden, false);
  assert.equal(h.$("#fc-again").textContent, "Start another feature");
});

test("a run from documents only has no ticket panel", () => {
  const h = harness();
  h.context.renderGenRun({ status: "done", logs: [], result: { cases_new: 12 } });
  assert.equal(h.$("#fc-coverage").hidden, true);
});

test("a failed run marks the step it stopped at and offers the form back", () => {
  const h = harness();
  h.context.renderGenRun({ status: "failed", error: "LLM timed out", logs: log("Pass 1: x"), result: {} });
  assert.match(h.$("#fc-run-steps").innerHTML, /<li class="failed"><b>Understand the feature/);
  assert.match(h.$("#fc-run-result").innerHTML, /LLM timed out/);
  assert.equal(h.$("#fc-open").hidden, true);
  assert.equal(h.$("#fc-again").textContent, "Back to the form");
});
