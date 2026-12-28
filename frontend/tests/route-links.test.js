// Shared links (#/features/<id>/...): a malformed or crafted link must not break the app
// or point its API calls at another endpoint (review finding 9 on #356).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(
  new URL("../src/compat/runtime/controllers/00-core.js", import.meta.url),
  "utf8",
);
const start = src.indexOf("const FEATURE_TOOL_SLUGS");
const end = src.indexOf("\n", src.indexOf("const FEATURE_TOOL_VIEWS"));
const fn = src.match(/function parseRoute[\s\S]*?\n}\n/)[0];
const parseRoute = new Function(`${src.slice(start, end)}\n${fn}; return parseRoute;`)();

test("feature tool links open that tool for the feature", () => {
  assert.deepEqual(parseRoute("#/features/6b2e6344edbf662c53470331/gap-analysis"), {
    view: "gap",
    feature: "6b2e6344edbf662c53470331",
  });
  assert.deepEqual(parseRoute("#/projects/p1/features"), { view: "features", project: "p1" });
});

test("a link that can't be decoded is ignored instead of throwing", () => {
  assert.equal(parseRoute("#/features/%E0"), null);
});

test("an id that isn't id-shaped is refused", () => {
  assert.equal(parseRoute("#/features/..%2F..%2Fapi-tokens"), null);
  assert.equal(parseRoute("#/projects/p1%3Fx%3D1"), null);
});
