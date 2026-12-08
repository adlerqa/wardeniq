import { useEffect, useRef, useState } from "react";

const runtimeGroupImports = {
  boot: [
    () => import("./controllers/00-core.js?raw"),
    () => import("./controllers/10-auth.js?raw"),
    () => import("./controllers/16-boot.js?raw"),
  ],
  dashboard: [() => import("./controllers/01-dashboard.js?raw")],
  projects: [() => import("./controllers/02-projects.js?raw")],
  workspace: [
    () => import("./controllers/03-features-and-usage.js?raw"),
    () => import("./controllers/04-test-cases.js?raw"),
    () => import("./controllers/05-step-workflows.js?raw"),
    () => import("./controllers/07-library-and-crud.js?raw"),
    () => import("./controllers/15-imports.js?raw"),
  ],
  configuration: [() => import("./controllers/06-configuration.js?raw")],
  analysis: [() => import("./controllers/08-code-analysis-and-cycles.js?raw")],
  mindmap: [() => import("./controllers/09-mind-map-and-jobs.js?raw")],
  users: [() => import("./controllers/11-users.js?raw")],
  validator: [() => import("./controllers/12-validator.js?raw")],
  gap: [() => import("./controllers/13-gap-analysis.js?raw")],
  testplan: [() => import("./controllers/14-test-plan.js?raw")],
  tokens: [() => import("./controllers/17-api-tokens.js?raw")],
};

const runtimeViewGroups = {
  dashboard: ["dashboard"],
  projects: ["projects"],
  features: ["projects", "workspace"],
  cases: ["projects", "workspace"],
  steps: ["workspace"],
  cycles: ["projects", "workspace", "analysis", "mindmap"],
  testcycles: ["projects", "workspace", "analysis", "mindmap"],
  mindmap: ["projects", "workspace", "mindmap"],
  develop: ["projects", "workspace", "mindmap"],
  jobs: ["projects", "workspace", "mindmap"],
  config: ["projects", "workspace", "configuration"],
  users: ["users", "tokens"],
  usage: ["workspace"],
  validator: ["workspace", "validator"],
  testplan: ["testplan"],
  gap: ["workspace", "gap"],
};

const runtimeGroupLoadPromises = new Map();
const runtimeLoadedGroups = new Set();
let runtimeBootLoadPromise;

function loadRuntimeGroup(group) {
  if (runtimeLoadedGroups.has(group)) return Promise.resolve();
  if (runtimeGroupLoadPromises.has(group)) return runtimeGroupLoadPromises.get(group);
  const imports = runtimeGroupImports[group];
  if (!imports) return Promise.reject(new Error(`Unknown runtime group: ${group}`));
  const promise = Promise.all(imports.map((loadChunk) => loadChunk()))
    .then((modules) => {
      if (group === "boot" && window.__WARDENIQ_RUNTIME_READY__) return;
      const script = document.createElement("script");
      script.dataset.wardeniqRuntime = "compat";
      script.dataset.wardeniqRuntimeGroup = group;
      script.textContent = `${modules.map((module) => module.default).join("\n")}\n//# sourceURL=wardeniq-compat-${group}.js`;
      document.body.appendChild(script);
      runtimeLoadedGroups.add(group);
    })
    .catch((error) => {
      runtimeGroupLoadPromises.delete(group);
      throw error;
    });
  runtimeGroupLoadPromises.set(group, promise);
  return promise;
}

async function loadRuntimeView(view) {
  const groups = runtimeViewGroups[view];
  if (!groups) throw new Error(`Unknown runtime view: ${view}`);
  for (const group of groups) await loadRuntimeGroup(group);
}

window.__WARDENIQ_LOAD_RUNTIME_VIEW__ = loadRuntimeView;

// Share the pending injection across effects, including StrictMode replays.
function loadRuntime() {
  if (window.__WARDENIQ_RUNTIME_READY__) return Promise.resolve();
  if (!runtimeBootLoadPromise) {
    runtimeBootLoadPromise = loadRuntimeGroup("boot")
      .then(() => {
        window.__WARDENIQ_RUNTIME_READY__ = true;
      })
      .catch((error) => {
        runtimeBootLoadPromise = undefined;
        throw error;
      });
  }
  return runtimeBootLoadPromise;
}

/**
 * Compatibility bridge for behavior that has not yet been migrated to React
 * state/hooks. Related controllers are loaded as classic scripts on navigation.
 */
export default function RuntimeBridge() {
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);
  const [pending, setPending] = useState(true);
  const retryPending = useRef(true);

  useEffect(() => {
    let active = true;
    loadRuntime().then(
      () => {
        if (!active) return;
        retryPending.current = false;
        setFailed(false);
        setPending(false);
      },
      (error) => {
        if (!active) return;
        console.error("Failed to load the WardenIQ compatibility runtime.", error);
        retryPending.current = false;
        setFailed(true);
        setPending(false);
      },
    );

    // Unsubscribe this effect, but keep the runtime's single-page listeners/timers.
    // The shared loader and window guard prevent StrictMode from double wiring.
    return () => {
      active = false;
    };
  }, [attempt]);

  function retry() {
    if (retryPending.current) return;
    retryPending.current = true;
    setPending(true);
    setAttempt((previous) => previous + 1);
  }

  if (!failed) return null;
  return (
    <div
      role="alert"
      aria-busy={pending}
      className="fixed inset-x-4 top-4 z-[10000] mx-auto max-w-lg rounded-xl border border-rose-400/30 bg-slate-900 p-5 text-slate-100 shadow-2xl"
    >
      <h2 className="text-lg font-semibold">WardenIQ could not initialize.</h2>
      <p className="mt-2 text-sm text-slate-300">
        Retry to finish starting the application. If the problem continues, check
        the browser console for details.
      </p>
      <button
        type="button"
        disabled={pending}
        onClick={retry}
        className="mt-4 rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-white transition hover:bg-sky-400 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400 disabled:cursor-wait disabled:opacity-50"
      >
        {pending ? "Retrying..." : "Retry"}
      </button>
    </div>
  );
}
