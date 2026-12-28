import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { JSDOM } from "jsdom";

// Create-project wizard: a repo selected as an app repo must stay selectable as the
// test repo (projects with one repo / no separate test repo). Runs the real wizard
// slice of 02-projects.js against a DOM.
const source = readFileSync(
  new URL("../src/compat/runtime/controllers/02-projects.js", import.meta.url),
  "utf8",
);
const wizardSrc = source.slice(
  source.indexOf("const REPO_KINDS = ["),
  source.indexOf('document.querySelectorAll(".cp-prov")', source.indexOf(".cp-repo-label-input\")")),
);

function wizard(names) {
  const { window } = new JSDOM(
    `<div id="new-proj-app-picker"></div><div id="new-proj-test-picker"></div>
     <span id="new-proj-app-count"></span><span id="new-proj-test-count"></span>
     <select id="repo-type"><option>app</option><option>app+tests</option><option>test</option></select>
     <select id="repo-kind"><option>mono</option><option>BE</option><option value="test" hidden disabled>test</option></select>`,
  );
  const { document } = window;
  const $ = (s) => document.querySelector(s);
  const api = new Function(
    "$", "document", "esc",
    `${wizardSrc}; return { NEW_PROJ, _renderCpRepoPickers, _newProjRepoPayloads, repoKindOptions, syncRepoKindToType, resetConnectRepoForm };`,
  )($, document, (s) => String(s));
  api.NEW_PROJ.available = names.map((full_name) => ({ full_name }));
  api._renderCpRepoPickers();
  const rows = (key) => [...$(`#new-proj-${key}-picker`).querySelectorAll(".cp-repo-row")];
  const row = (key, name) =>
    rows(key).find((r) => r.querySelector("b").textContent === name);
  return {
    row,
    $,
    api,
    kinds: (key, name) =>
      [...row(key, name).querySelectorAll("option")].map((o) => o.value),
    names: (key) => rows(key).map((r) => r.querySelector("b").textContent),
    click: (key, name) =>
      row(key, name).querySelector("button")
        .dispatchEvent(new window.MouseEvent("click", { bubbles: true })),
    setKind: (key, name, kind) => {
      const sel = row(key, name).querySelector("select");
      sel.value = kind;
      sel.dispatchEvent(new window.Event("change", { bubbles: true }));
    },
    payloads: () => api._newProjRepoPayloads(api.NEW_PROJ.appRepos, api.NEW_PROJ.testRepos),
  };
}

test("an app-selected repo is offered first in the test picker", () => {
  const w = wizard(["o/a", "o/b", "o/mono"]);
  w.click("app", "o/mono");
  assert.deepEqual(w.names("app"), ["o/mono", "o/a", "o/b"]);
  assert.deepEqual(w.names("test"), ["o/mono", "o/a", "o/b"]);
  assert.match(w.row("test", "o/mono").textContent, /Selected as an app repo/);
});

test("one repo picked in both sections is connected once, as app + tests", () => {
  const w = wizard(["o/mono"]);
  w.click("app", "o/mono");
  w.setKind("app", "o/mono", "mono");
  w.click("test", "o/mono");
  // The name is edited on the app row only; the kind shows on both and stays in step.
  assert.equal(w.row("test", "o/mono").querySelector("input"), null);
  assert.equal(w.row("test", "o/mono").querySelector("select").value, "mono");
  w.setKind("test", "o/mono", "infra");
  assert.equal(w.row("app", "o/mono").querySelector("select").value, "infra");
  assert.equal(w.payloads()[0].kind, "infra");
  w.setKind("app", "o/mono", "mono");
  assert.equal(w.row("test", "o/mono").querySelector("select").value, "mono");
  assert.equal(w.row("app", "o/mono").querySelector("select").value, "mono");
  assert.deepEqual(w.payloads(), [
    { full_name: "o/mono", label: "mono", kind: "mono", repo_type: "app", contains_tests: true },
  ]);
});

test("the kind can be chosen before adding, and every kind is offered", () => {
  const w = wizard(["o/web", "o/api"]);
  const options = [...w.row("app", "o/web").querySelectorAll("option")].map((o) => o.value);
  assert.deepEqual(options, ["mono", "BE", "FE", "infra"]);
  assert.equal(w.row("app", "o/web").querySelector("select").value, "mono");
  w.setKind("app", "o/web", "FE");
  assert.deepEqual(w.payloads(), []);
  w.click("app", "o/api"); // re-renders the list
  w.click("app", "o/web");
  assert.deepEqual(w.payloads().map((r) => [r.full_name, r.kind]), [["o/api", "mono"], ["o/web", "FE"]]);
});

test("Test is a kind for test-only repos, never for a repo that is also the app", () => {
  const w = wizard(["o/mono"]);
  w.click("test", "o/mono");
  assert.ok(w.kinds("test", "o/mono").includes("test"));
  assert.equal(w.row("test", "o/mono").querySelector("select").value, "test");
  w.click("app", "o/mono"); // now it holds the app too
  assert.deepEqual(w.kinds("test", "o/mono"), ["mono", "BE", "FE", "infra"]);
  assert.deepEqual(w.kinds("app", "o/mono"), ["mono", "BE", "FE", "infra"]);
  assert.equal(w.payloads()[0].kind, "mono");
});

test("a connected app repo already labelled Test shows it but cannot be set to it", () => {
  const html = wizard([]).api.repoKindOptions("test", "app");
  assert.match(html, /<option value="" selected disabled>Test<\/option>/);
  assert.doesNotMatch(html, /value="test"/);
});

test("connect form: Kind follows Type", () => {
  const { $, api } = wizard([]);
  const choose = (type) => {
    $("#repo-type").value = type;
    api.syncRepoKindToType();
    return [$("#repo-kind").value, $("#repo-kind").options[2].disabled];
  };
  assert.deepEqual(choose("test"), ["test", false]);
  assert.deepEqual(choose("app+tests"), ["mono", true]);
  $("#repo-kind").value = "BE";
  assert.deepEqual(choose("app"), ["BE", true]);
});

test("connect form: opening a project resets the Type and Kind left by the last one", async () => {
  const { $, api } = wizard([]);
  const openSrc = source.slice(
    source.indexOf("window.openProjectSettings = async"),
    source.indexOf("window.selectProject"),
  );
  const window = {};
  new Function(
    "window", "$", "document", "api", "resetConnectRepoForm",
    `let currentProject, PD_PROVIDER;
     const showProjectDetail = () => {}, loadProjects = async () => {},
       renderBreadcrumbs = () => {}, refreshProjectPatStatus = () => {};
     ${openSrc}`,
  )(window, $, { querySelectorAll: () => [] }, async () => ({}), api.resetConnectRepoForm);

  const form = () => [$("#repo-type").value, $("#repo-kind").value, $("#repo-kind").options[2].disabled];
  for (const [type, kind] of [["test", "test"], ["app", "BE"], ["app+tests", "mono"]]) {
    $("#repo-type").value = type;
    api.syncRepoKindToType();
    $("#repo-kind").value = kind;
    await window.openProjectSettings("next");
    assert.deepEqual(form(), ["app", "mono", true], `after ${type} / ${kind}`);
  }
});

test("separate app and test repos are still connected separately", () => {
  const w = wizard(["o/api", "o/e2e"]);
  w.click("app", "o/api");
  w.click("test", "o/e2e");
  assert.deepEqual(
    w.payloads().map((r) => [r.full_name, r.repo_type, r.kind, r.contains_tests]),
    [["o/api", "app", "mono", false], ["o/e2e", "test", "test", false]],
  );
});

test("removing the app role leaves the repo as a plain test repo", () => {
  const w = wizard(["o/mono"]);
  w.click("app", "o/mono");
  w.click("test", "o/mono");
  w.click("app", "o/mono");
  assert.deepEqual(w.payloads().map((r) => [r.repo_type, r.kind]), [["test", "test"]]);
  assert.ok(w.row("test", "o/mono").querySelector("select"));
});
