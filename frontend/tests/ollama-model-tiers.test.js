import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// The Ollama model dropdown is a short list grouped by the memory a computer needs. This runs
// the real 06-configuration.js code (same sandbox style as cpu-warning-estimate.test.js) with a
// stubbed page, and checks the list and how it renders.

const read = (name) =>
  readFileSync(new URL(`../src/compat/runtime/controllers/${name}`, import.meta.url), "utf8");
const source = read("06-configuration.js");
const core = read("00-core.js");
const escSource = core.slice(
  core.indexOf("const esc = (s) =>"),
  core.indexOf("const escAttr = esc;") + "const escAttr = esc;".length,
);
// Only the model list and the two functions that render it.
const listSource = source.slice(
  source.indexOf("// Local Ollama models:"),
  source.indexOf('if ($("#cfg-llm-model-select")) {'),
);

function harness() {
  const nodes = new Map();
  const $ = (selector) => {
    if (!nodes.has(selector)) {
      nodes.set(selector, { innerHTML: "", value: "", style: {}, textContent: "" });
    }
    return nodes.get(selector);
  };
  const context = vm.createContext({ $, console });
  vm.runInContext(escSource, context);
  vm.runInContext(
    listSource + "\nthis.__out = { PREDEFINED_MODELS, OLLAMA_MODEL_GROUPS, updateModelOptions };",
    context,
  );
  return { $, ...context.__out };
}

test("the Ollama list is short, has unique ids and every model has a known group", () => {
  const { PREDEFINED_MODELS, OLLAMA_MODEL_GROUPS } = harness();
  const groups = new Set(Array.from(OLLAMA_MODEL_GROUPS, (g) => g.id));
  const ids = Array.from(PREDEFINED_MODELS.ollama, (m) => m.id);
  assert.ok(ids.length <= 6, `${ids.length} models; keep the list short`);
  assert.equal(new Set(ids).size, ids.length, "duplicate model id");
  for (const m of PREDEFINED_MODELS.ollama) {
    assert.ok(groups.has(m.group), `${m.id} has unknown group ${m.group}`);
    assert.match(m.id, /^[a-z0-9._-]+:[a-z0-9._-]+$/i, `${m.id} is not name:tag`);
  }
});

test("the built-in default and the recommended model are listed, the dropped ones are not", () => {
  const { PREDEFINED_MODELS } = harness();
  const ids = Array.from(PREDEFINED_MODELS.ollama, (m) => m.id);
  assert.equal(ids[0], "qwen3:4b-instruct-2507-q4_K_M", "the built-in default is the first entry");
  assert.ok(ids.includes("qwen2.5:3b"), "the lighter option stays listed");
  // Measured and dropped: slower with no clear quality gain (granite also wrote many empty cases).
  assert.ok(!ids.includes("qwen2.5:7b"));
  assert.ok(!ids.includes("granite3.3:8b"));
  const recommended = PREDEFINED_MODELS.ollama.find((m) => m.id === "qwen3:4b-instruct-2507-q4_K_M");
  assert.match(recommended.label, /recommended/);
});

test("models that think before answering are not offered", () => {
  const { PREDEFINED_MODELS } = harness();
  for (const m of PREDEFINED_MODELS.ollama) {
    assert.ok(!/^qwen3:(8b|14b|32b)$/.test(m.id), `${m.id} thinks by default`);
    assert.ok(!/deepseek-r1|gpt-oss/.test(m.id), `${m.id} is a reasoning model`);
  }
});

test("Ollama renders one optgroup per tier, in order, and selects the saved listed model", () => {
  const { $, PREDEFINED_MODELS, OLLAMA_MODEL_GROUPS, updateModelOptions } = harness();
  updateModelOptions("ollama", "qwen3:4b-instruct-2507-q4_K_M");
  const html = $("#cfg-llm-model-select").innerHTML;
  const titles = [...html.matchAll(/<optgroup label="([^"]+)">/g)].map((m) => m[1]);
  // A tier with no model (the 16 GB tier, now empty) is not rendered. Arrays made inside the vm
  // sandbox have another realm's prototype, so compare plain copies.
  const used = new Set(Array.from(PREDEFINED_MODELS.ollama, (m) => m.group));
  const expected = Array.from(OLLAMA_MODEL_GROUPS).filter((g) => used.has(g.id)).map((g) => g.title);
  assert.deepEqual(titles, expected);
  assert.ok(expected.length >= 2, "at least the 8 GB and 32 GB tiers are shown");
  assert.match(html, /<option value="qwen3:4b-instruct-2507-q4_K_M" selected>/);
  assert.equal((html.match(/selected/g) || []).length, 1);
  assert.ok(!html.includes("current setting"));
});

test("a saved model that is not in the list is kept and selected, not replaced", () => {
  // Before, an unlisted saved model fell back to the first entry and Save overwrote it.
  const { $, updateModelOptions } = harness();
  updateModelOptions("ollama", "llama3.2:3b");
  const html = $("#cfg-llm-model-select").innerHTML;
  assert.match(html, /^<option value="llama3\.2:3b" selected>llama3\.2:3b — current setting<\/option>/);
  assert.equal((html.match(/selected/g) || []).length, 1);
  assert.ok(!/<option value="qwen2\.5:3b" selected>/.test(html));
  // A model dropped from the list (qwen2.5:7b) stays selected for someone who chose it earlier.
  updateModelOptions("ollama", "qwen2.5:7b");
  const kept = $("#cfg-llm-model-select").innerHTML;
  assert.match(kept, /^<option value="qwen2\.5:7b" selected>qwen2\.5:7b — current setting<\/option>/);
  assert.equal((kept.match(/selected/g) || []).length, 1);
});

test("a saved model name is escaped before it goes into the page", () => {
  const { $, updateModelOptions } = harness();
  updateModelOptions("ollama", '"><img src=x onerror=alert(1)>');
  const html = $("#cfg-llm-model-select").innerHTML;
  assert.ok(!html.includes("<img"), html);
});

test("no saved model selects the first entry", () => {
  const { $, updateModelOptions } = harness();
  updateModelOptions("ollama", "");
  const html = $("#cfg-llm-model-select").innerHTML;
  assert.match(html, /<option value="qwen3:4b-instruct-2507-q4_K_M" selected>/);
  assert.ok(!html.includes("current setting"));
});

test("other providers keep a flat list with no optgroups, and also keep an unlisted saved model", () => {
  const { $, updateModelOptions } = harness();
  updateModelOptions("openai", "gpt-4o");
  let html = $("#cfg-llm-model-select").innerHTML;
  assert.ok(!html.includes("<optgroup"));
  assert.match(html, /<option value="gpt-4o" selected>/);
  updateModelOptions("openai", "gpt-9-custom");
  html = $("#cfg-llm-model-select").innerHTML;
  assert.match(html, /<option value="gpt-9-custom" selected>gpt-9-custom — current setting/);
});

test("the pull command is shown for Ollama and cleared for other providers", () => {
  const { $, updateModelOptions } = harness();
  $("#cfg-llm-model-select").value = "qwen3:4b-instruct-2507-q4_K_M";
  updateModelOptions("ollama", "qwen3:4b-instruct-2507-q4_K_M");
  const hint = $("#cfg-model-pull-hint");
  assert.match(hint.innerHTML, /ollama pull qwen3:4b-instruct-2507-q4_K_M/);
  assert.match(hint.innerHTML, /docker compose exec ollama ollama pull/);
  updateModelOptions("bedrock", "");
  assert.equal(hint.innerHTML, "");
  updateModelOptions("openai", "gpt-4o");
  assert.equal(hint.innerHTML, "");
});

test("DeepSeek and NVIDIA each have a short curated list of the exact ids their services use", () => {
  const { PREDEFINED_MODELS } = harness();
  assert.deepEqual(Array.from(PREDEFINED_MODELS.deepseek, (m) => m.id), ["deepseek-flash"]);
  assert.deepEqual(Array.from(PREDEFINED_MODELS.nvidia, (m) => m.id), [
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "minimaxai/minimax-m3.1-flash",
  ]);
});

test("the help text follows the provider and hides when there is nothing to say", () => {
  const { $, updateModelOptions } = harness();
  const el = $("#cfg-model-guidance");
  updateModelOptions("ollama", "qwen2.5:3b");
  assert.match(el.textContent, /pick the group that matches/);
  assert.equal(el.style.display, "");
  updateModelOptions("openai-compatible", "");
  assert.match(el.textContent, /server you run yourself/);
  assert.ok(!/pick the group/.test(el.textContent), "Ollama advice must not show for a custom server");
  updateModelOptions("openai", "gpt-4o");
  assert.equal(el.textContent, "");
  assert.equal(el.style.display, "none");
  updateModelOptions("nvidia", "");
  assert.match(el.textContent, /build\.nvidia\.com/);
});

test("llama.cpp offers the same models as Hugging Face repo:quant ids, grouped by memory", () => {
  const { PREDEFINED_MODELS, OLLAMA_MODEL_GROUPS, $, updateModelOptions } = harness();
  const ids = Array.from(PREDEFINED_MODELS.llamacpp, (m) => m.id);
  assert.equal(ids.length, PREDEFINED_MODELS.ollama.length);
  for (const id of ids) assert.match(id, /^[\w.-]+\/[\w.-]+-GGUF:Q4_K_M$/, id);
  const groups = new Set(Array.from(OLLAMA_MODEL_GROUPS, (g) => g.id));
  for (const m of PREDEFINED_MODELS.llamacpp) assert.ok(groups.has(m.group), m.id);
  updateModelOptions("llamacpp", ids[2]);
  const html = $("#cfg-llm-model-select").innerHTML;
  assert.equal((html.match(/<optgroup/g) || []).length, 2, "8 GB and 32 GB; the 16 GB tier is empty");
  assert.ok(html.includes(`<option value="${ids[2]}" selected>`));
});

test("llama.cpp shows the exact server command, needs no key, and says what answers", () => {
  const { $, updateModelOptions } = harness();
  const id = "unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M";
  $("#cfg-llm-model-select").value = id;
  updateModelOptions("llamacpp", id);
  const hint = $("#cfg-model-pull-hint").innerHTML;
  assert.match(hint, new RegExp(`llama-server -hf ${id.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} --port 8080 -c 8192`));
  assert.match(hint, /--host 0\.0\.0\.0/);
  assert.ok(!/ollama pull/.test(hint));
  assert.match($("#cfg-model-guidance").textContent, /no API key/);
  assert.match($("#cfg-model-guidance").textContent, /started with/);
});
