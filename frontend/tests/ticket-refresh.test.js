import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// Refresh tickets on the feature page: offered only on the latest version of a feature read
// from Jira, and it says what changed before anything is made. Runs the real controller code.
const read = (name) =>
  readFileSync(new URL(`../src/compat/runtime/controllers/${name}`, import.meta.url), "utf8");
const core = read("00-core.js");
const escSource = core.slice(
  core.indexOf("const esc = (s) =>"),
  core.indexOf("const escAttr = esc;") + "const escAttr = esc;".length,
);
const all = read("03-features-and-usage.js");
const source = all.slice(all.indexOf("function renderTickets(f)"), all.indexOf("function renderMatchKey(f)"));

function load() {
  const nodes = new Map();
  const $ = (sel) => {
    if (!nodes.has(sel)) nodes.set(sel, { innerHTML: "", hidden: false });
    return nodes.get(sel);
  };
  const context = vm.createContext({ $, window: {} });
  vm.runInContext(escSource, context);
  vm.runInContext(source, context);
  return { $, context };
}

const feature = (extra) => ({
  id: "f2", jira_keys: ["BK-1"], jira_links: [{ key: "BK-1", url: "" }],
  versions: [{ id: "f1", version: 1 }, { id: "f2", version: 2 }], ...extra,
});

test("the button shows on the latest version of a feature read from Jira only", () => {
  const { $, context } = load();
  context.renderTickets(feature());
  assert.match($("#d-tickets").innerHTML, /Refresh tickets/);
  context.renderTickets(feature({ id: "f1" }));
  assert.doesNotMatch($("#d-tickets").innerHTML, /Refresh tickets/);
  context.renderTickets(feature({ jira_keys: [] }));
  assert.doesNotMatch($("#d-tickets").innerHTML, /Refresh tickets/);
});

test("the summary lists new, changed and removed tickets and offers the next version", () => {
  const { context } = load();
  const html = context.ticketRefreshSummary({
    changes: {
      added: [{ key: "BK-4", summary: "Refund <a> card" }],
      changed: [{ key: "BK-2", summary: "Buy" }],
      removed: [{ key: "BK-3", summary: "Redeem" }],
      unchanged: 1,
    },
  });
  assert.match(html, /New: <b>BK-4<\/b> Refund &lt;a&gt; card/);
  assert.match(html, /Changed: <b>BK-2<\/b>/);
  assert.match(html, /No longer in Jira: <b>BK-3<\/b>/);
  assert.match(html, /Make the next version/);
});

test("nothing new in Jira offers no version", () => {
  const { context } = load();
  const html = context.ticketRefreshSummary({ changes: { added: [], changed: [], removed: [], unchanged: 3 } });
  assert.match(html, /Nothing new in Jira: 3 ticket/);
  assert.doesNotMatch(html, /Make the next version/);
});
