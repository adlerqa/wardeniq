import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { Linter } from "eslint";
import { JSDOM } from "jsdom";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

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
  .concat("\nglobalThis.testLoadRuntime = loadRuntime;\nglobalThis.testLoadRuntimeView = loadRuntimeView;\nglobalThis.testViewNames = Object.keys(runtimeViewGroups);\nglobalThis.testLoadRuntimeGroup = loadRuntimeGroup;\nglobalThis.testGroupNames = Object.keys(runtimeGroupImports);");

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
    viewNames: context.testViewNames,
    loadRuntimeGroup: context.testLoadRuntimeGroup,
    groupNames: context.testGroupNames,
    requestedFiles,
    scripts,
    window,
    document,
  };
}

function globalMember(node) {
  if (
    node?.type !== "MemberExpression" ||
    node.object.type !== "Identifier" ||
    !["window", "globalThis"].includes(node.object.name)
  ) return null;
  return node.computed
    ? (node.property.type === "Literal" ? node.property.value : null)
    : node.property.name;
}

function controllerDependencies(text) {
  let result;
  const linter = new Linter();
  linter.defineRule("dependencies", {
    create(context) {
      const calls = [];
      const assignments = [];
      const members = [];
      const strings = [];
      return {
        CallExpression(node) { calls.push(node); },
        AssignmentExpression(node) { assignments.push(node); },
        MemberExpression(node) { members.push(node); },
        Literal(node) { if (typeof node.value === "string") strings.push(node.value); },
        TemplateElement(node) { strings.push(node.value.raw); },
        "Program:exit"() {
          const scopes = context.getSourceCode().scopeManager.scopes;
          const references = new Map(scopes.flatMap((scope) =>
            scope.references.map((reference) => [reference.identifier, reference]),
          ));
          const globals = scopes[0].variables;
          const isGlobalObject = (node) => {
            const variable = references.get(node)?.resolved;
            return !variable || (variable.scope.type === "global" && !variable.defs.length);
          };
          const definitions = new Set(
            globals.filter((variable) => variable.defs.length).map((variable) => variable.name),
          );
          for (const assignment of assignments) {
            const name = globalMember(assignment.left);
            if (name && isGlobalObject(assignment.left.object) &&
                /FunctionExpression$/.test(assignment.right.type)) definitions.add(name);
          }
          result = {
            definitions,
            references,
            globalMembers: new Set(members.filter((node) =>
              globalMember(node) && isGlobalObject(node.object),
            )),
            domLookups: new Set(calls.filter((node) =>
              node.callee.type === "Identifier" && node.callee.name === "$" &&
              (!references.get(node.callee)?.resolved ||
                references.get(node.callee).resolved.scope.type === "global"),
            )),
            functions: new Map(globals.flatMap((variable) => variable.defs.flatMap((definition) => {
              const node = definition.node.type === "VariableDeclarator"
                ? definition.node.init : definition.node;
              return node && /Function/.test(node.type) ? [[variable.name, node]] : [];
            }))),
            escaped: new Set([
              ...[...references.values()].filter((reference) =>
                reference.isRead() &&
                (!reference.resolved || reference.resolved.scope.type === "global") &&
                !(reference.identifier.parent.type === "CallExpression" &&
                  reference.identifier.parent.callee === reference.identifier),
              ).map((reference) => reference.identifier.name),
              ...members.filter((node) =>
                isGlobalObject(node.object) &&
                !(node.parent.type === "CallExpression" && node.parent.callee === node) &&
                !(node.parent.type === "AssignmentExpression" && node.parent.left === node),
              ).map(globalMember).filter(Boolean),
            ]),
            strings,
            writes: new Set(assignments.filter((node) =>
              globalMember(node.left) && isGlobalObject(node.left.object),
            ).map((node) => globalMember(node.left))),
            loads: new Set(calls.filter((node) =>
              node.callee.type === "Identifier" &&
              ["loadViewRuntime", "navigateTo"].includes(node.callee.name) &&
              (!references.get(node.callee)?.resolved ||
                references.get(node.callee).resolved.scope.type === "global"),
            )),
            calls: calls.flatMap((node) => {
              const name = node.callee.type === "Identifier"
                ? node.callee.name : globalMember(node.callee);
              if (!name) return [];
              if (node.callee.type === "MemberExpression" && !isGlobalObject(node.callee.object)) return [];
              const variable = references.get(node.callee)?.resolved;
              if (variable && variable.scope.type !== "global") return [];
              if (variable && !variable.defs.length) return [];
              if (node.callee.type === "MemberExpression" &&
                  globals.some((v) => v.name === name && !v.defs.length)) return [];
              return [{ name, node }];
            }),
          };
        },
      };
    },
  });
  const messages = linter.verify(text, {
    parserOptions: { ecmaVersion: "latest", sourceType: "script" },
    env: { browser: true, es2022: true },
    rules: { dependencies: "error" },
  }, { allowInlineConfig: false });
  assert.deepEqual(messages, [], "Controller dependency analysis must parse every file");
  return result;
}

function successfulViews(node, truthy, analysis) {
  if (node.type === "UnaryExpression" && node.operator === "!") {
    return successfulViews(node.argument, !truthy, analysis);
  }
  if (node.type === "LogicalExpression" &&
      ((node.operator === "&&" && truthy) || (node.operator === "||" && !truthy))) {
    return [...successfulViews(node.left, truthy, analysis), ...successfulViews(node.right, truthy, analysis)];
  }
  if (truthy && node.type === "AwaitExpression" && analysis.loads.has(node.argument) &&
      ["Literal", "Identifier"].includes(node.argument.arguments[0]?.type)) {
    const argument = node.argument.arguments[0];
    const binding = analysis.references.get(argument)?.resolved;
    if (argument.type === "Identifier" && binding?.references.some((reference) => reference.isWrite())) {
      return [];
    }
    return [argument.type === "Literal" ? argument.value : {
      parameter: binding || argument.name,
    }];
  }
  return [];
}

function exits(node) {
  return ["ReturnStatement", "ThrowStatement"].includes(node.type) ||
    (node.type === "BlockStatement" && node.body.length > 0 && exits(node.body.at(-1)));
}

function guardedViews(node, analysis) {
  const views = new Set();
  const bindings = new Map();
  for (let child = node, parent = node.parent; parent; child = parent, parent = parent.parent) {
    if (/Function/.test(parent.type)) break;
    if (parent.type === "IfStatement" && child !== parent.test) {
      successfulViews(parent.test, child === parent.consequent, analysis).forEach((view) => views.add(view));
      const test = parent.test;
      if (test.type === "BinaryExpression" &&
          (child === parent.consequent ? ["===", "=="] : ["!==", "!="]).includes(test.operator)) {
        const [identifier, value] = test.left.type === "Identifier"
          ? [test.left, test.right] : [test.right, test.left];
        if (identifier.type === "Identifier" && value.type === "Literal") {
          bindings.set(analysis.references.get(identifier)?.resolved || identifier.name, value.value);
        }
      }
    }
    if (parent.type === "LogicalExpression" && ["&&", "||"].includes(parent.operator) && child === parent.right) {
      successfulViews(parent.left, parent.operator === "&&", analysis).forEach((view) => views.add(view));
    }
    if (parent.type === "BlockStatement") {
      for (const previous of parent.body.slice(0, parent.body.indexOf(child))) {
        if (previous.type === "IfStatement" && exits(previous.consequent) && !previous.alternate) {
          successfulViews(previous.test, false, analysis).forEach((view) => views.add(view));
        }
      }
    }
  }
  return new Set([...views].flatMap((view) =>
    typeof view === "string" ? [view] : bindings.has(view.parameter) ? [bindings.get(view.parameter)] : [],
  ));
}

function truthyGlobals(node, globalMembers) {
  if (node.type === "LogicalExpression" && node.operator === "&&") {
    return [...truthyGlobals(node.left, globalMembers), ...truthyGlobals(node.right, globalMembers)];
  }
  const name = globalMembers.has(node) && globalMember(node);
  return name ? [name] : [];
}

function executionContexts(analyses, viewFiles, elementViews = new Map(), groupFiles = {}) {
  const functions = new Map();
  const calls = Object.entries(analyses).flatMap(([file, analysis]) =>
    analysis.calls.map((call) => ({ ...call, file })),
  );
  const globalMembers = new Set(Object.values(analyses).flatMap((analysis) => [...analysis.globalMembers]));
  const domLookups = new Set(Object.values(analyses).flatMap((analysis) => [...analysis.domLookups]));
  const filesForViews = (views) => new Set([...views].flatMap((view) => viewFiles[view] || []));
  for (const analysis of Object.values(analyses)) {
    for (const [name, node] of analysis.functions) {
      // Only infer a function's context when all known uses are direct, guarded calls.
      const pattern = new RegExp(`\\b${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\(`);
      if (Object.values(analyses).some((other) =>
        other.escaped.has(name) || other.strings.some((text) => pattern.test(text)),
      )) continue;
      const callers = calls.filter((call) => call.name === name);
      if (!callers.length) continue;
      const contexts = callers.map((call) =>
        filesForViews(guardedViews(call.node, analyses[call.file])),
      );
      functions.set(node, new Set([...contexts[0]].filter((file) =>
        contexts.every((context) => context.has(file)),
      )));
    }
  }
  const stateFiles = new Map();
  for (const [file, analysis] of Object.entries(analyses)) {
    for (const name of analysis.writes) {
      const writers = Object.keys(analyses).filter((path) => analyses[path].writes.has(name));
      if (writers.length === 1) {
        stateFiles.set(name, Object.values(groupFiles).find((files) => files.includes(file)) || [file]);
      }
    }
  }
  return (node) => {
    const files = new Set();
    for (let child = node, parent = node.parent; parent; child = parent, parent = parent.parent) {
      for (const file of functions.get(parent) || []) files.add(file);
      if (parent.type === "IfStatement" && child === parent.consequent) {
        for (const name of truthyGlobals(parent.test, globalMembers)) {
          for (const file of stateFiles.get(name) || []) files.add(file);
        }
      }
      if (/Function/.test(parent.type) && parent.parent?.type === "AssignmentExpression") {
        const target = parent.parent.left;
        if (parent.parent.right === parent && target.type === "MemberExpression" &&
            !target.computed && /^on/.test(target.property.name) &&
            domLookups.has(target.object) &&
            target.object.arguments[0]?.type === "Literal") {
          const view = elementViews.get(target.object.arguments[0].value);
          for (const file of viewFiles[view] || []) files.add(file);
        }
      }
    }
    return files;
  };
}

function missingDependencies(analyses, files, bootFiles, viewFiles, contextualFiles = () => []) {
  const available = new Set([...bootFiles, ...files].flatMap((file) =>
    [...analyses[file].definitions],
  ));
  return files.flatMap((file) => analyses[file].calls.flatMap(({ name, node }) => {
    if (available.has(name)) return [];
    const guardedFiles = [
      ...[...guardedViews(node, analyses[file])].flatMap((view) => viewFiles[view] || []),
      ...contextualFiles(node),
    ];
    if (guardedFiles.some((path) => analyses[path].definitions.has(name))) return [];
    const owners = Object.keys(analyses).filter((path) => analyses[path].definitions.has(name));
    return [`${file}:${node.loc.start.line}: ${name} requires ${owners.join(", ") || "an unknown definition"}`];
  }));
}

async function runtimeLayout() {
  const initial = harness();
  await initial.loadRuntime();
  const bootFiles = initial.requestedFiles;
  const groupFiles = {};
  for (const group of initial.groupNames) {
    const h = harness();
    await h.loadRuntimeGroup(group);
    groupFiles[group] = h.requestedFiles;
  }
  const viewFiles = {};
  for (const view of initial.viewNames) {
    const h = harness();
    await h.loadRuntime();
    await h.loadRuntimeView(view);
    viewFiles[view] = h.requestedFiles.filter((file) => !bootFiles.includes(file));
  }
  return { bootFiles, viewFiles, groupFiles };
}

async function renderedElementViews() {
  const vite = await createServer({
    configFile: "./vite.config.js",
    appType: "custom",
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, hmr: false },
  });
  try {
    const { default: ApplicationFrame } = await vite.ssrLoadModule("/src/layouts/ApplicationFrame.jsx");
    const dom = new JSDOM(renderToStaticMarkup(createElement(ApplicationFrame)));
    try {
      return new Map([...dom.window.document.querySelectorAll(".view [id]")].map((element) =>
        [`#${element.id}`, element.closest(".view").id.replace(/^view-/, "")],
      ));
    } finally {
      dom.window.close();
    }
  } finally {
    await vite.close();
  }
}

// Check executable calls, not generated handler strings or computed function names.
test("every view's function calls are defined in boot or its loaded groups", async () => {
  const { bootFiles, viewFiles, groupFiles } = await runtimeLayout();
  const analyses = Object.fromEntries(Object.entries(controllerSources).map(([file, text]) =>
    [file, controllerDependencies(text)],
  ));
  const contextualFiles = executionContexts(analyses, viewFiles, await renderedElementViews(), groupFiles);
  const failures = Object.entries(viewFiles).flatMap(([view, files]) =>
    missingDependencies(analyses, files, bootFiles, viewFiles, contextualFiles).map((failure) => `${view}: ${failure}`),
  );
  assert.deepEqual(failures, [], "Unguarded cross-group runtime calls");
});

test("dependency analysis respects local scope and requires a successful matching view load", () => {
  const analyses = {
    boot: controllerDependencies("function shared() {} async function loadViewRuntime() {}"),
    other: controllerDependencies("window.remote = () => {};"),
  };
  function check(text) {
    analyses.view = controllerDependencies(text);
    return missingDependencies(analyses, ["view"], ["boot"], { other: ["other"], wrong: [] });
  }
  assert.deepEqual(check(`
    const local = () => {};
    function run(remote, window) { remote(); window.remote(); local(); shared(); setTimeout(local); }
    window.own = () => {};
    window.own();
  `), []);
  assert.equal(check("function run() { remote(); }").length, 1);
  assert.equal(check("window.remote();").length, 1);
  assert.deepEqual(check('async function run() { if (await loadViewRuntime("other")) remote(); }'), []);
  assert.deepEqual(check('async function run() { if (!(await loadViewRuntime("other"))) return; remote(); }'), []);
  for (const text of [
    'async function run() { if (!(await loadViewRuntime("wrong"))) return; remote(); }',
    'async function run() { await loadViewRuntime("other"); remote(); }',
    'async function run() { if (await loadViewRuntime("other")) {} remote(); }',
    'async function run() { if (!await loadViewRuntime("other")) remote(); }',
    'async function run() { if (loadViewRuntime("other")) remote(); }',
    'async function run(loadViewRuntime) { if (await loadViewRuntime("other")) remote(); }',
  ]) assert.equal(check(text).length, 1, text);
});

test("initializer context requires every caller to have loaded the same view", () => {
  const router = `async function navigateTo(v) {
    if (!(await loadViewRuntime(v))) return;
    if (v === "target") initialize();
  }`;
  function check(dispatch = router, body = "remote();") {
    const analyses = {
      boot: controllerDependencies("async function loadViewRuntime() {}"),
      router: controllerDependencies(dispatch),
      view: controllerDependencies(`function initialize() { ${body} }`),
      target: controllerDependencies("window.remote = () => {};"),
      elsewhere: controllerDependencies("function misplaced() {}"),
    };
    const views = { active: ["view"], target: ["view", "target"] };
    return missingDependencies(analyses, ["view"], ["boot", "router"], views,
      executionContexts(analyses, views));
  }
  assert.deepEqual(check(), []);
  assert.equal(check(router.replace("if (!(await loadViewRuntime(v))) return;", "")).length, 1);
  assert.equal(check(`${router}\nfunction unguarded() { initialize(); }`).length, 1);
  assert.equal(check(router, "remote(); misplaced();").length, 1);
  assert.equal(check(`${router}\nconst callback = initialize;`).length, 1);
  assert.equal(check(`async function navigateTo(v) {
    if (!(await loadViewRuntime(v))) return;
    { const v = "target"; if (v === "target") initialize(); }
  }`).length, 1);
  assert.equal(check(`async function navigateTo(v) {
    if (!(await loadViewRuntime(v))) return;
    v = "target";
    if (v === "target") initialize();
  }`).length, 1);
});

test("DOM callbacks and guarded runtime state prove only their own group's availability", () => {
  function check(text, extraSources = {}) {
    const analyses = Object.fromEntries(Object.entries({
      boot: "const $ = () => {};",
      view: text,
      target: "window.activeContext = true; window.remote = () => {};",
      peer: "function fromPeer() {}",
      elsewhere: "function misplaced() {}",
      ...extraSources,
    }).map(([file, value]) => [file, controllerDependencies(value)]));
    const views = { active: ["view"], target: ["target", "peer"] };
    const contexts = executionContexts(analyses, views,
      new Map([["#target-input", "target"]]), { target: ["target", "peer"] });
    return missingDependencies(analyses, ["view"], ["boot"], views, contexts);
  }
  assert.deepEqual(check('$("#target-input").onchange = () => remote();'), []);
  assert.equal(check('$("#unknown-input").onchange = () => remote();').length, 1);
  assert.equal(check('$("#target-input").onchange = () => { remote(); misplaced(); };').length, 1);
  assert.equal(check('function bind($) { $("#target-input").onchange = () => remote(); }').length, 1);
  assert.deepEqual(check("function refresh() { if (window.activeContext) { remote(); fromPeer(); } }"), []);
  assert.equal(check("function refresh() { remote(); }").length, 1);
  assert.equal(check("function refresh() { if (!window.activeContext) remote(); }").length, 1);
  assert.equal(check("function refresh(window) { if (window.activeContext) remote(); }").length, 1);
  assert.equal(check("function refresh() { if (window.activeContext) remote(); }",
    { otherWriter: "window.activeContext = true;" }).length, 1);
});

test("the dependency gate rejects moving the shared confirmation helper out of boot", async () => {
  const { bootFiles, viewFiles, groupFiles } = await runtimeLayout();
  const coreFile = "./controllers/00-core.js?raw";
  const casesFile = "./controllers/04-test-cases.js?raw";
  const core = controllerSources[coreFile];
  const start = core.indexOf("function openCaseConfirmation(");
  const end = core.indexOf("function uiConfirm(", start);
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  const misplaced = {
    ...controllerSources,
    [coreFile]: core.slice(0, start) + core.slice(end),
    [casesFile]: core.slice(start, end) + controllerSources[casesFile],
  };
  const analyses = Object.fromEntries(Object.entries(misplaced).map(([file, text]) =>
    [file, controllerDependencies(text)],
  ));
  const contextualFiles = executionContexts(analyses, viewFiles, await renderedElementViews(), groupFiles);
  const failures = missingDependencies(analyses, viewFiles.projects, bootFiles, viewFiles, contextualFiles);
  assert.equal(failures.filter((failure) => failure.includes("openCaseConfirmation")).length, 2);
});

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
