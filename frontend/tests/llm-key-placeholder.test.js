import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// A server you run yourself (llama.cpp, LM Studio, Docker Model Runner, vLLM) needs no API
// key, and the backend no longer sends an empty Authorization header for it, so the LLM key box
// must not say a key is required for a custom OpenAI-compatible endpoint. Hosted providers
// still require one.

const source = readFileSync(
  new URL("../src/compat/runtime/controllers/06-configuration.js", import.meta.url),
  "utf8",
);
const fnSource = source.slice(
  source.indexOf("function updateLlmFieldPlaceholders"),
  source.indexOf("function updateEmbedFieldPlaceholders") > 0
    ? source.indexOf("function updateEmbedFieldPlaceholders")
    : source.indexOf("function updateSmtpPasswordPlaceholder"),
);

function placeholderFor(provider) {
  const nodes = new Map();
  const $ = (selector) => {
    if (!nodes.has(selector)) nodes.set(selector, { placeholder: "" });
    return nodes.get(selector);
  };
  const context = vm.createContext({ $, LLM_SETTINGS: {} });
  vm.runInContext(fnSource + "\nthis.__fn = updateLlmFieldPlaceholders;", context);
  context.__fn(provider, {});
  return $("#cfg-llm-key").placeholder;
}

test("the API key is optional for a custom OpenAI-compatible endpoint and for llama.cpp", () => {
  assert.match(placeholderFor("openai-compatible"), /^Optional/);
  assert.match(placeholderFor("llamacpp"), /^Optional/);
});

test("the API key is still required for hosted providers", () => {
  for (const provider of ["openai", "anthropic", "gemini", "mistral", "groq", "deepseek", "nvidia"]) {
    assert.equal(placeholderFor(provider), "API key is required", provider);
  }
});
