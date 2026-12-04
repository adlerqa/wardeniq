import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(
  new URL("../src/compat/runtime/RuntimeBridge.jsx", import.meta.url),
  "utf8",
);
const controllersDirectory = new URL(
  "../src/compat/runtime/controllers/",
  import.meta.url,
);
const controllerFiles = readdirSync(controllersDirectory)
  .filter((name) => name.endsWith(".js"))
  .sort();
const controllerSources = Object.fromEntries(
  controllerFiles.map((name) => [
    `./controllers/${name}?raw`,
    readFileSync(new URL(name, controllersDirectory), "utf8"),
  ]),
);
const loaderSource = source
  .replace(/^import \{[^}]+\} from "react";\s*/m, "")
  .replace(
    /\(\) => import\("(\.\/controllers\/[^"]+\?raw)"\)/g,
    (_, path) => `() => __loadController(${JSON.stringify(path)})`,
  )
  .split("/**\n * Compatibility bridge")[0]
  .concat("\nglobalThis.testLoadRuntime = loadRuntime;\nglobalThis.testLoadRuntimeView = loadRuntimeView;");

function harness({
  ready = false,
  beforeAppend = () => {},
  loadController = (path) => Promise.resolve({
    default: controllerSources[path],
  }),
} = {}) {
  const scripts = [];
  const requestedFiles = [];
  const window = { __WARDENIQ_RUNTIME_READY__: ready };
  const document = {
    createElement() {
      return { dataset: {}, textContent: "" };
    },
    body: {
      appendChild(script) {
        beforeAppend(script, window);
        scripts.push(script);
      },
    },
  };
  const context = vm.createContext({
    __loadController(path) {
      requestedFiles.push(path);
      return loadController(path);
    },
    document,
    window,
  });
  vm.runInContext(loaderSource, context);

  return {
    loadRuntime: context.testLoadRuntime,
    loadRuntimeView: context.testLoadRuntimeView,
    requestedFiles,
    scripts,
    window,
    document,
  };
}

test("loads only boot controllers in one classic script at startup", async () => {
  const importedFiles = Array.from(
    source.matchAll(
      /\(\) => import\("\.\/controllers\/([^"]+)\?raw"\)/g,
    ),
    (match) => match[1],
  );
  assert.equal(importedFiles.length, 18);
  assert.deepEqual([...importedFiles].sort(), controllerFiles);
  const h = harness();
  const bootFiles = ["00-core.js", "10-auth.js", "16-boot.js"];

  await h.loadRuntime();

  assert.equal(h.scripts.length, 1);
  assert.deepEqual(
    h.requestedFiles,
    bootFiles.map((name) => `./controllers/${name}?raw`),
  );
  assert.equal(h.scripts[0].dataset.wardeniqRuntime, "compat");
  assert.equal(h.scripts[0].type, undefined);
  assert.equal(
    h.scripts[0].textContent,
    `${bootFiles.map((name) => controllerSources[`./controllers/${name}?raw`]).join("\n")}\n//# sourceURL=wardeniq-compat-boot.js`,
  );
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, true);
});

test("loads and caches screen dependency groups on demand", async () => {
  const h = harness();
  await h.loadRuntime();
  await Promise.all([h.loadRuntimeView("features"), h.loadRuntimeView("features")]);
  await h.loadRuntimeView("features");
  assert.deepEqual(h.scripts.map((script) => script.dataset.wardeniqRuntimeGroup), [
    "boot", "projects", "workspace",
  ]);
  assert.deepEqual(h.requestedFiles, [
    "./controllers/00-core.js?raw",
    "./controllers/10-auth.js?raw",
    "./controllers/16-boot.js?raw",
    "./controllers/02-projects.js?raw",
    "./controllers/03-features-and-usage.js?raw",
    "./controllers/04-test-cases.js?raw",
    "./controllers/05-step-workflows.js?raw",
    "./controllers/07-library-and-crud.js?raw",
    "./controllers/15-imports.js?raw",
  ]);
});

test("retries a failed screen group without reloading successful groups", async () => {
  const failure = new Error("screen chunk failure");
  let attempts = 0;
  const h = harness({
    loadController(path) {
      if (path.endsWith("03-features-and-usage.js?raw") && attempts++ === 0) {
        return Promise.reject(failure);
      }
      return Promise.resolve({ default: controllerSources[path] });
    },
  });
  await h.loadRuntime();
  await assert.rejects(h.loadRuntimeView("features"), (error) => error === failure);
  await h.loadRuntimeView("features");
  assert.equal(attempts, 2);
  assert.deepEqual(h.scripts.map((script) => script.dataset.wardeniqRuntimeGroup), [
    "boot", "projects", "workspace",
  ]);
});

test("navigation waits for loading and ignores an older pending navigation", async () => {
  const coreSource = controllerSources["./controllers/00-core.js?raw"];
  const start = coreSource.indexOf("// ---- nav ----");
  const end = coreSource.indexOf('document\n  .querySelectorAll("nav button")', start);
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  const views = [
    { id: "view-dashboard", hidden: true },
    { id: "view-projects", hidden: true },
  ];
  const title = { textContent: "" };
  let resolveDashboard;
  const dashboard = new Promise((resolve) => { resolveDashboard = resolve; });
  const context = vm.createContext({
    window: { __WARDENIQ_LOAD_RUNTIME_VIEW__: (view) =>
      view === "dashboard" ? dashboard : Promise.resolve() },
    document: { querySelectorAll: (selector) => selector === ".view" ? views : [] },
    $: () => title,
    TITLES: { dashboard: "Dashboard", projects: "Projects" },
    showProjectList() {},
    loadProjects() {},
    loadSyncStatus() {},
    renderBreadcrumbs() {},
    updateBackbar() {},
    enforceViewerReadOnly() {},
    history: { replaceState() {} },
    localStorage: { setItem() {} },
    setTimeout() {},
    console,
    toast() {},
    currentViewName: "",
    currentProject: null,
    currentFeature: null,
  });
  vm.runInContext(`${coreSource.slice(start, end)}\nglobalThis.testNavigateTo = navigateTo;`, context);
  const first = context.testNavigateTo("dashboard");
  assert.equal(views[0].hidden, true);
  assert.equal(await context.testNavigateTo("projects"), true);
  resolveDashboard();
  assert.equal(await first, false);
  assert.equal(title.textContent, "Projects");
  assert.equal(views[1].hidden, false);
});

test("reports a dynamic import failure and allows a later retry", async () => {
  const failure = new Error("temporary chunk download failure");
  const attempts = new Map();
  const h = harness({
    loadController(path) {
      const count = (attempts.get(path) ?? 0) + 1;
      attempts.set(path, count);
      if (path.endsWith("00-core.js?raw") && count === 1) {
        return Promise.reject(failure);
      }
      return Promise.resolve({ default: controllerSources[path] });
    },
  });

  await assert.rejects(h.loadRuntime(), (error) => error === failure);
  assert.equal(h.scripts.length, 0);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, false);

  await h.loadRuntime();

  assert.equal(attempts.get("./controllers/00-core.js?raw"), 2);
  assert.equal(h.scripts.length, 1);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, true);
});

test("shares an in-flight load and does not inject the runtime twice", async () => {
  const h = harness({
    beforeAppend(script, window) {
      assert.equal(window.__WARDENIQ_RUNTIME_READY__, false);
    },
  });

  const firstLoad = h.loadRuntime();
  const secondLoad = h.loadRuntime();
  assert.strictEqual(firstLoad, secondLoad);
  assert.equal(h.scripts.length, 0);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, false);

  await Promise.all([firstLoad, secondLoad]);
  await h.loadRuntime();

  assert.equal(h.scripts.length, 1);
});

test("does not inject when the window is already ready", async () => {
  const h = harness({ ready: true });

  await h.loadRuntime();

  assert.equal(h.scripts.length, 0);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, true);
});

test("rechecks readiness before a pending injection", async () => {
  const h = harness();
  const pendingLoad = h.loadRuntime();
  h.window.__WARDENIQ_RUNTIME_READY__ = true;

  await pendingLoad;

  assert.equal(h.scripts.length, 0);
});

test("reports a failed insertion to concurrent callers and allows a later retry", async () => {
  let appendCount = 0;
  const failure = new Error("temporary insertion failure");
  const h = harness({
    beforeAppend() {
      appendCount++;
      if (appendCount === 1) throw failure;
    },
  });

  const firstLoad = h.loadRuntime();
  const secondLoad = h.loadRuntime();
  assert.strictEqual(firstLoad, secondLoad);
  await Promise.all([
    assert.rejects(firstLoad, (error) => error === failure),
    assert.rejects(secondLoad, (error) => error === failure),
  ]);
  assert.equal(h.scripts.length, 0);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, false);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(appendCount, 1);

  await h.loadRuntime();
  await h.loadRuntime();

  assert.equal(appendCount, 2);
  assert.equal(h.scripts.length, 1);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, true);
});

test("turns synchronous script creation failures into retryable rejections", async () => {
  const h = harness();
  const failure = new Error("script creation failure");
  const createElement = h.document.createElement;
  h.document.createElement = () => {
    throw failure;
  };
  await assert.rejects(h.loadRuntime(), (error) => error === failure);

  assert.equal(h.scripts.length, 0);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, false);
  h.document.createElement = createElement;
  await h.loadRuntime();
  assert.equal(h.scripts.length, 1);
  assert.equal(h.window.__WARDENIQ_RUNTIME_READY__, true);
});
