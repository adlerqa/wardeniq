"""Pluggable LLM client — local Ollama or a hosted provider (OpenAI / Anthropic /
Mistral / any OpenAI-compatible endpoint). One `chat_json` entrypoint; the rest of
the app never cares which provider is configured.
"""
import json
import math
import os
import time

import httpx

import usage
from core.logging_setup import get_logger
from prompts import SYSTEM, build_prompt, TYPE_GUIDANCE

log = get_logger("llm")

# Upper bound on the context window requested from a local Ollama model. Kept modest by
# default because a large num_ctx on a CPU-only container thrashes memory; raise it when
# the host can afford it (see coverage.excerpt_total_chars, which scales the amount of
# source code shown to the reviewer from this same number).
OLLAMA_MAX_NUM_CTX = int(os.getenv("OLLAMA_MAX_NUM_CTX", "8192"))

# A call whose prompt does not fit in the window above is given a larger one, up to this
# limit, instead of being sent anyway. Ollama refuses a prompt longer than the window it
# loaded the model with ("request exceeds the available context size"), so without this the
# call fails twice and its part of the output is lost (a real run lost its edge cases this
# way). Only such an oversized call is affected: everything that fits keeps the window it
# had. Set it to 0, or to OLLAMA_MAX_NUM_CTX or less, to switch the growth off.
OLLAMA_AUTO_NUM_CTX_MAX = int(os.getenv("OLLAMA_AUTO_NUM_CTX_MAX", "16384"))

# Rough characters per token, used to estimate a prompt's size before it is sent. Measured on
# qwen3: a 37,646-character prompt was 9,597 tokens (3.9 characters per token); 3.5 leans toward
# overestimating, so a prompt that barely fits is not refused, at the cost of sometimes asking
# for a larger window than strictly needed.
_CHARS_PER_TOKEN = 3.5
# Tokens added for the chat template and the JSON-format instruction around the two messages.
_PROMPT_OVERHEAD_TOKENS = 200
# Window sizes are rounded up to a multiple of this, so the window changes in a few steps
# rather than at every size (Ollama reloads the model whenever the window it is asked for
# changes).
_CTX_STEP = 4096


def ollama_window(system: str, user: str, requested: int | None) -> int:
    """The context window to ask a local Ollama model for.

    `requested` is what the caller wants (default 8192), held to OLLAMA_MAX_NUM_CTX as before.
    When the estimated prompt does not fit in that, the window is raised to the next multiple
    of 4096 that does, but never above OLLAMA_AUTO_NUM_CTX_MAX. A prompt that fits, or one that
    cannot be made to fit, gets the plain capped window, so existing behaviour is unchanged.
    """
    window = min(requested or 8192, OLLAMA_MAX_NUM_CTX)
    limit = OLLAMA_AUTO_NUM_CTX_MAX
    if limit <= window:
        return window
    needed = int(len(system or "") + len(user or "")) / _CHARS_PER_TOKEN + _PROMPT_OVERHEAD_TOKENS
    if needed <= window:
        return window
    stepped = -(-int(needed) // _CTX_STEP) * _CTX_STEP
    return min(stepped, limit)

# The output limit sent to a provider that cannot run without one (Anthropic, Bedrock) when
# the caller did not choose one. It used to be chat_json's own default; that default is now
# None, so a caller that never chose a limit does not get one imposed on a local Ollama model
# (see _raw_chat), while those two providers receive exactly what they always did.
DEFAULT_MAX_TOKENS = 4000


def _timeout_from_env(raw: str | None, name: str = "LLM_TIMEOUT_SECONDS") -> float | None:
    """Parse a timeout setting (LLM_TIMEOUT_SECONDS, or `name`). Blank, invalid or
    non-finite/non-positive means "unset"."""
    value = (raw or "").strip()
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        log.warning("Ignoring %s=%r: not a number", name, value)
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        log.warning(
            "Ignoring %s=%r: must be finite and greater than 0", name, value
        )
        return None
    return seconds


# One timeout (seconds) for every LLM call. Unset keeps each call site's built-in
# default (180-300 s for generation, 300 s Ollama / 120 s hosted elsewhere; Bedrock keeps
# botocore's 60 s). A CPU-only Ollama can need several minutes per call, so raise it
# there instead of failing passes.
LLM_TIMEOUT_SECONDS = _timeout_from_env(os.getenv("LLM_TIMEOUT_SECONDS"))


def resolve_timeout(default: float) -> float:
    """LLM_TIMEOUT_SECONDS when configured, otherwise the call site's own default."""
    return LLM_TIMEOUT_SECONDS if LLM_TIMEOUT_SECONDS is not None else default

TEST_TYPES = list(TYPE_GUIDANCE.keys())  # functional, e2e, api, nfr

DEFAULT_BASE = {
    "openai": "https://api.openai.com",
    "mistral": "https://api.mistral.ai",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    # Groq is OpenAI-compatible and very fast (free tier available). It uses the same
    # /v1/chat/completions path as the openai branch below, so no special handling.
    "groq": "https://api.groq.com/openai",
    # DeepSeek and NVIDIA are OpenAI-compatible too, so they use the same /v1/chat/completions
    # branch as openai/groq. Their base URLs are fixed, so the user never types an endpoint.
    # llama.cpp's own server (llama-server) runs on the user's computer and needs no API key.
    # wardenIQ runs in Docker, where "localhost" is the container, so the default reaches the
    # host as host.docker.internal. The Endpoint URL field overrides it.
    "llamacpp": "http://host.docker.internal:8080",
    "deepseek": "https://api.deepseek.com",
    "nvidia": "https://integrate.api.nvidia.com",
}


# Providers that run on the user's own computer and work with no API key.
KEYLESS_PROVIDERS = {"llamacpp", "openai-compatible"}


# Models that reject an explicit `temperature` (GPT-5+ / GPT-6 / o-series and similar only
# allow the provider default). Learned at runtime on the first rejection, then
# reused so we never waste a second call on the same model in this process.
_NO_CUSTOM_TEMPERATURE: set[str] = set()


def _rejects_temperature(err: Exception) -> bool:
    """True when a Bedrock (botocore ClientError) failure is a validation error about
    the temperature parameter, e.g. Claude 4.7+ refusing a non-default value."""
    error = (getattr(err, "response", None) or {}).get("Error") or {}
    code = error.get("Code", "")
    message = (error.get("Message") or str(err)).lower()
    return code == "ValidationException" and "temperature" in message


def _friendly_model_error(provider: str, model: str, r) -> RuntimeError:
    """Turn a hosted-provider 400/404 into an actionable message about the model
    id (the usual cause when a custom/typed model doesn't exist for the account),
    surfacing the provider's own error text."""
    detail = ""
    try:
        j = r.json()
        detail = (j.get("error") or {}).get("message") or j.get("message") or ""
    except Exception:  # noqa: BLE001
        detail = (r.text or "").strip()[:200]
    msg = (f"model '{model}' was rejected by {provider} (HTTP {r.status_code}) — "
           f"check the exact model id exists and your API key has access to it.")
    return RuntimeError(f"{msg} Provider said: {detail}" if detail else msg)



# Waits (seconds) between retries of a model call that failed for a passing reason.
TRANSIENT_RETRY_WAITS = tuple(
    float(x) for x in os.getenv("LLM_TRANSIENT_RETRY_WAITS", "2,6,15").split(",") if x.strip())
_TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


def _is_transient(e: Exception) -> bool:
    """A failure worth retrying: no connection, a timeout, or the provider busy."""
    if isinstance(e, httpx.TransportError):        # connect/read errors, timeouts, resets
        return True
    if isinstance(e, httpx.HTTPStatusError):
        return e.response is not None and e.response.status_code in _TRANSIENT_STATUS
    return isinstance(e, (ConnectionError, TimeoutError))

class LLM:
    def __init__(self, provider="ollama", model="qwen2.5:7b", api_key="",
                 base_url="", ollama_url="http://localhost:11434", region=""):
        self.provider = provider or "ollama"
        self.model = model
        self.api_key = (api_key or "").strip()
        self.ollama_url = (ollama_url or "http://localhost:11434").strip().rstrip("/")
        self.base_url = (base_url or DEFAULT_BASE.get(self.provider, "")).strip().rstrip("/")
        # AWS region for Bedrock (ignored by every other provider).
        self.region = (region or "").strip()
        # Local Ollama calls whose prompt plus reply did not fit the context window (see
        # _note_context_overflow). A caller that wants to report them (the generation
        # pipeline) remembers len() before its calls and reads what was added.
        self.context_overflows: list[dict] = []

    def _note_context_overflow(self, user: str, prompt_tokens: int, reply_tokens: int, context: int):
        """Record and log an Ollama call that needed more tokens than its context window.

        Ollama does not fail such a call. It keeps writing and, to make room, throws away part
        of the earlier text, which is the instructions and evidence at the start of the prompt
        (its own server log says "truncated"); the reply then parses fine but may ignore the
        rules it was given. A tester on a CPU-only machine found it by reading that log: the
        combined E2E call used 5,117 prompt tokens and wrote 4,250 in an 8,192-token window,
        and the app said nothing."""
        task = next((line[5:].strip() for line in str(user or "").splitlines()
                     if line.startswith("TASK:")), "")[:80]
        entry = {"model": self.model, "task": task, "prompt_tokens": int(prompt_tokens),
                 "reply_tokens": int(reply_tokens), "context": int(context)}
        self.context_overflows.append(entry)
        log.warning(
            "ollama call %r for %s used %d tokens (%d prompt + %d reply) in a %d-token context "
            "window: Ollama dropped part of the earlier text while writing, so the reply may "
            "ignore the instructions. Raise OLLAMA_MAX_NUM_CTX if the machine has the memory, "
            "or use a model with a longer context.",
            task or "(untitled)", self.model, prompt_tokens + reply_tokens, prompt_tokens,
            reply_tokens, context)

    # ---- AWS Bedrock helpers -------------------------------------------------
    def _aws_creds(self) -> tuple[str, str, str]:
        """Bedrock's credential field is the unified `api_key`, holding
        `accessKeyId:secretAccessKey` (optionally `:sessionToken`). Blank means
        "use the default AWS credential chain" — env vars, ~/.aws, or the machine's
        IAM role (the recommended path for an air-gapped deployment)."""
        raw = self.api_key or ""
        if ":" in raw:
            parts = [p.strip() for p in raw.split(":")]
            return parts[0], parts[1], (parts[2] if len(parts) > 2 else "")
        return "", "", ""

    def _bedrock_client(self, timeout_seconds: float | None = None):
        import boto3  # lazy — only needed when Bedrock is selected
        ak, sk, tok = self._aws_creds()
        kw = {"region_name": self.region or None}
        if ak and sk:
            kw["aws_access_key_id"] = ak
            kw["aws_secret_access_key"] = sk
            if tok:
                kw["aws_session_token"] = tok
        session = boto3.session.Session(**kw)
        client_kw = {}
        if timeout_seconds:
            from botocore.config import Config
            client_kw["config"] = Config(connect_timeout=timeout_seconds,
                                         read_timeout=timeout_seconds)
        # base_url doubles as an optional private VPC/PrivateLink endpoint.
        return session.client("bedrock-runtime", endpoint_url=(self.base_url or None),
                              **client_kw)

    def _bedrock_chat(self, system, user, temperature, max_tokens,
                      timeout_seconds: float | None = None) -> str:
        # Converse is model-agnostic across Claude / Llama / Mistral / Titan / Nova,
        # so switching Bedrock models needs no code change.
        client = self._bedrock_client(timeout_seconds)
        inference = {"maxTokens": max_tokens or DEFAULT_MAX_TOKENS}
        # Claude 4.7 and later (and other newer models) answer a non-default
        # temperature with a ValidationException. Same approach as the OpenAI path:
        # drop it on the first rejection, remember the model, and retry once.
        if self.model not in _NO_CUSTOM_TEMPERATURE:
            inference["temperature"] = temperature
        request = {
            "modelId": self.model,
            "system": [{"text": system + " Respond with a single JSON object only."}],
            "messages": [{"role": "user", "content": [{"text": user}]}],
            "inferenceConfig": inference,
        }
        try:
            resp = client.converse(**request)
        except Exception as e:  # noqa: BLE001 — botocore is imported lazily
            if "temperature" not in inference or not _rejects_temperature(e):
                raise
            _NO_CUSTOM_TEMPERATURE.add(self.model)
            retry_inference = {k: v for k, v in inference.items() if k != "temperature"}
            resp = client.converse(**{**request, "inferenceConfig": retry_inference})
        u = resp.get("usage") or {}
        usage.record(self.model, u.get("inputTokens", 0), u.get("outputTokens", 0), kind="llm")
        parts = (resp.get("output", {}).get("message", {}) or {}).get("content", []) or []
        return "".join(p.get("text", "") for p in parts if isinstance(p, dict))

    def _ollama_headers(self) -> dict:
        """Optional bearer auth for a SECURED/remote Ollama (e.g. one behind a reverse
        proxy or a hosted endpoint). Plain local Ollama needs none, so this is empty
        unless an API key/token is configured."""
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    # ---- unified JSON chat ---------------------------------------------------
    def chat_json(self, system: str, user: str, num_ctx: int = 8192,
                  temperature: float = 0.2, max_tokens: int | None = None, retries: int = 1,
                  timeout_seconds: float | None = None, transient_retry: bool = True) -> dict:
        """JSON from the model. `retries` re-asks after unparseable JSON; `transient_retry`
        retries network drops / rate limits with waits (off where a caller keeps its own
        time budget, e.g. automation coverage review)."""
        last = None
        for _ in range(retries + 1):
            try:
                content = (self._raw_chat_with_retry(system, user, num_ctx, temperature, max_tokens,
                                                     timeout_seconds=timeout_seconds)
                           if transient_retry else
                           self._raw_chat(system, user, num_ctx, temperature, max_tokens,
                                          timeout_seconds=timeout_seconds))
                parsed = json.loads(_extract_json(content))
            except json.JSONDecodeError as e:
                last = e  # malformed JSON -> retry once
                continue
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(f"LLM request failed ({self.provider}): {e}") from e
            if not isinstance(parsed, dict):
                raise RuntimeError("LLM JSON response must be an object")
            return parsed
        raise RuntimeError(f"LLM returned unparseable JSON ({self.provider}): {last}")

    def _raw_chat_with_retry(self, system, user, num_ctx, temperature, max_tokens,
                             timeout_seconds: float | None = None) -> str:
        """_raw_chat, retried with growing waits when the failure is passing: the network
        dropped, the request timed out, or the provider is rate-limiting or overloaded
        (429, 5xx, Anthropic's 529). One lost connection then no longer fails a whole
        coverage batch. Anything else (bad key, no credit, unknown model) fails at once."""
        for attempt, wait in enumerate(TRANSIENT_RETRY_WAITS + (None,)):
            try:
                return self._raw_chat(system, user, num_ctx, temperature, max_tokens,
                                      timeout_seconds=timeout_seconds)
            except Exception as e:  # noqa: BLE001
                if wait is None or not _is_transient(e):
                    raise
                log.warning("LLM call failed (%s), retrying in %ss (attempt %d of %d): %s",
                            self.provider, wait, attempt + 1, len(TRANSIENT_RETRY_WAITS), e)
                time.sleep(wait)
        raise RuntimeError("unreachable")  # pragma: no cover

    def _raw_chat(self, system, user, num_ctx, temperature, max_tokens,
                  timeout_seconds: float | None = None) -> str:
        if self.provider == "bedrock":
            # Bedrock never honoured the per-call timeouts: unset LLM_TIMEOUT_SECONDS keeps
            # botocore's own 60 s connect/read timeout, which retries a timed-out call.
            if LLM_TIMEOUT_SECONDS is None:
                timeout = None
            else:
                timeout = timeout_seconds or LLM_TIMEOUT_SECONDS
            return self._bedrock_chat(system, user, temperature, max_tokens,
                                      timeout_seconds=timeout)
        if self.provider == "ollama":
            # Cap num_ctx for local Ollama to prevent memory thrashing/crashes on CPU.
            # Configurable because the cap also bounds how much source code the Mind Map
            # reviewer can be shown (see coverage.excerpt_total_chars): on a machine with
            # RAM to spare, raising OLLAMA_MAX_NUM_CTX widens the code window and directly
            # improves coverage accuracy. Default is unchanged at 8192. A prompt that does not
            # fit in that gets a larger window (see ollama_window) rather than a refusal.
            ollama_ctx = ollama_window(system, user, num_ctx)
            if ollama_ctx > min(num_ctx or 8192, OLLAMA_MAX_NUM_CTX):
                log.info("ollama prompt of about %d characters needs more than the %d-token "
                         "window; asking for %d tokens", len(system or "") + len(user or ""),
                         min(num_ctx or 8192, OLLAMA_MAX_NUM_CTX), ollama_ctx)
            options = {"temperature": temperature, "num_ctx": ollama_ctx}
            # An output limit the caller chose is sent as num_predict. Ollama otherwise lets a
            # reply run until the client's timeout, and a small model that falls into a
            # repetition loop writes thousands of tokens (about 20,000 in 30 minutes in one
            # observed run). None means the caller chose no limit, so none is imposed; a limit
            # nobody tuned for this model could cut off an answer that used to finish.
            if max_tokens and max_tokens > 0:
                options["num_predict"] = int(max_tokens)
            r = httpx.post(f"{self.ollama_url}/api/chat",
                           timeout=timeout_seconds or resolve_timeout(300.0),
                           headers=self._ollama_headers(), json={
                "model": self.model, "stream": False, "format": "json",
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}],
                "options": options})
            # Ollama answers 404 when the model isn't pulled yet — turn that into an
            # actionable instruction instead of a bare HTTP error.
            if r.status_code == 404:
                raise RuntimeError(
                    f"the model '{self.model}' isn't downloaded in Ollama yet. Download it with: "
                    f"docker compose exec ollama ollama pull {self.model}  — or pick a model that's "
                    f"already installed (see: docker compose exec ollama ollama list).")
            r.raise_for_status()
            data = r.json()
            usage.record(self.model, data.get("prompt_eval_count", 0),
                         data.get("eval_count", 0), kind="llm")
            prompt_tokens = data.get("prompt_eval_count") or 0
            reply_tokens = data.get("eval_count") or 0
            if prompt_tokens + reply_tokens > ollama_ctx:
                self._note_context_overflow(user, prompt_tokens, reply_tokens, ollama_ctx)
            if options.get("num_predict") and data.get("done_reason") == "length":
                # The reply was cut off at the limit, so the JSON is probably truncated; the
                # repair step in the generation pipeline expects exactly this.
                log.warning("ollama reply for %s was cut off at its %d-token output limit",
                            self.model, options["num_predict"])
            # Ollama can return "content": null (e.g. an empty/truncated generation)
            # instead of "" — normalize so every caller can rely on a plain string
            # ("" meaning "no content") regardless of which provider answered.
            return (data.get("message") or {}).get("content") or ""
        if self.provider == "anthropic":
            r = httpx.post(f"{self.base_url}/v1/messages",
                           timeout=timeout_seconds or resolve_timeout(120.0),
                           headers={"x-api-key": self.api_key,
                                    "anthropic-version": "2023-06-01",
                                    "content-type": "application/json"},
                           json={"model": self.model, "max_tokens": max_tokens or DEFAULT_MAX_TOKENS,
                                 "system": system + " Respond with a single JSON object only.",
                                 "messages": [{"role": "user", "content": user}]})
            if r.status_code in (400, 404):
                raise _friendly_model_error(self.provider, self.model, r)
            r.raise_for_status()
            data = r.json()
            u = data.get("usage") or {}
            usage.record(self.model, u.get("input_tokens", 0),
                         u.get("output_tokens", 0), kind="llm")
            return "".join(b.get("text", "") for b in data.get("content", []))
        # openai / mistral / any OpenAI-compatible / gemini
        if self.provider == "gemini":
            url = f"{self.base_url}/chat/completions"
        else:
            url = f"{self.base_url}/v1/chat/completions"
        headers = {"Content-Type": "application/json"}
        # A local OpenAI-compatible server (llama.cpp, LM Studio, vLLM, Docker Model Runner)
        # needs no key. Sending "Bearer " with nothing after it is an illegal header value
        # and fails before any request leaves, so the header is added only when a key exists.
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {"model": self.model,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": user}]}
        # Only send an explicit temperature to models that accept one. Newer models
        # (GPT-5 / o-series) allow just the provider default and 400 on any value;
        # once we've seen that for a model we stop sending it (no wasted retries).
        if self.model not in _NO_CUSTOM_TEMPERATURE:
            payload["temperature"] = temperature
        # A local llama.cpp server loads its model into memory on the first request after it
        # was idle, which took longer than 120 s in a real test (so pressing Save on a model
        # that was not loaded yet failed with a timeout). It gets the same 300 s default as
        # local Ollama; hosted providers keep 120 s.
        timeout = timeout_seconds or resolve_timeout(300.0 if self.provider == "llamacpp" else 120.0)
        r = httpx.post(url, timeout=timeout, headers=headers, json=payload)
        # First time a model rejects the temperature: remember it, drop the param,
        # and retry once. Subsequent calls skip temperature upfront.
        if r.status_code == 400 and "temperature" in (r.text or "").lower():
            _NO_CUSTOM_TEMPERATURE.add(self.model)
            payload.pop("temperature", None)
            r = httpx.post(url, timeout=timeout, headers=headers, json=payload)
        if r.status_code in (400, 404):
            raise _friendly_model_error(self.provider, self.model, r)
        r.raise_for_status()
        data = r.json()
        u = data.get("usage") or {}
        usage.record(self.model, u.get("prompt_tokens", 0),
                     u.get("completion_tokens", 0), kind="llm")
        # OpenAI-compatible providers (OpenAI / Mistral / Groq / Gemini) can return
        # "content": null (refusals, tool-call-only replies, content filtering) or
        # even an empty "choices" list. Normalize to "" instead of raising
        # IndexError/None so callers get the same "no content" signal for every
        # provider, matching the Ollama/Anthropic/Bedrock branches above.
        choices = data.get("choices") or []
        if not choices:
            return ""
        message = choices[0].get("message") or {}
        return message.get("content") or ""

    # ---- test-case generation -----------------------------------------------
    def generate_testcases(self, test_type: str, requirement_text: str, target: int | None = None) -> list[dict]:
        data = self.chat_json(SYSTEM, build_prompt(test_type, requirement_text, target))
        cases = data.get("test_cases", [])
        if not isinstance(cases, list):
            cases = []
        return [self._normalize(c, test_type) for c in cases if isinstance(c, dict)]

    @staticmethod
    def _normalize(case: dict, test_type: str) -> dict:
        steps = []
        raw_steps = case.get("steps", [])
        if not isinstance(raw_steps, list):
            raw_steps = []
        for s in raw_steps:
            if isinstance(s, dict) and (s.get("action") or s.get("expected")):
                steps.append({"action": str(s.get("action", "")).strip(),
                              "expected": str(s.get("expected", "")).strip()})
        raw_tags = case.get("tags", [])
        if isinstance(raw_tags, str):
            raw_tags = [raw_tags]
        elif not isinstance(raw_tags, list):
            raw_tags = []
        return {
            "title": str(case.get("title", "Untitled")).strip(),
            "type": test_type,
            "priority": str(case.get("priority", "P2")).strip() or "P2",
            "preconditions": str(case.get("preconditions", "")).strip(),
            "tags": [str(t).strip().lower() for t in raw_tags if str(t).strip()],
            "steps": steps,
        }

    def health(self) -> dict:
        if self.provider == "ollama":
            try:
                r = httpx.get(
                    f"{self.ollama_url}/api/tags",
                    timeout=10.0,
                    headers=self._ollama_headers(),
                )
                r.raise_for_status()
                models = [m.get("name", "") for m in r.json().get("models", [])]
                return {"ok": any(self.model.split(":")[0] in m for m in models),
                        "provider": "ollama", "models": models}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "provider": "ollama", "error": str(e)}
        if self.provider == "bedrock":
            # Config-state check (no free ping): a model + region is the minimum;
            # credentials may come from the IAM role, so we don't require api_key.
            return {"ok": bool(self.model and self.region), "provider": "bedrock"}
        if self.provider in KEYLESS_PROVIDERS:
            # A server the user runs themselves needs no key, so a key is not part of
            # "configured": a model and an address are.
            return {"ok": bool(self.model and self.base_url), "provider": self.provider}
        # hosted: we can't cheaply ping without spending a call; report config state
        return {"ok": bool(self.api_key and self.model), "provider": self.provider}

    def _ollama_loaded_models(self):
        """What Ollama's `/api/ps` lists as loaded right now: a list (empty when nothing is
        loaded), or None when Ollama cannot be reached or the answer cannot be read."""
        try:
            r = httpx.get(f"{self.ollama_url}/api/ps", timeout=2.0,
                          headers=self._ollama_headers())
            r.raise_for_status()
            listed = r.json().get("models") or []
        except Exception:  # noqa: BLE001 — unreachable, not JSON, or not an object
            return None
        loaded = [m for m in listed if isinstance(m, dict)]
        return None if listed and not loaded else loaded   # unreadable entries are not "empty"

    @staticmethod
    def _placement(loaded: list):
        """"cpu", "gpu" or "mixed" from `/api/ps` entries, or None if the sizes make no sense.

        Each entry has `size` (the model's total bytes) and `size_vram` (the bytes held in
        GPU memory): 0 means it runs on CPU, all of it means GPU, in between is split. The
        server's hardware decides this, not one model, so every loaded model counts.
        """
        try:
            total = sum(int(m.get("size") or 0) for m in loaded)
            vram = sum(int(m.get("size_vram") or 0) for m in loaded)
        except (TypeError, ValueError):
            return None
        if total <= 0:
            return None
        if vram <= 0:
            return "cpu"
        return "gpu" if vram >= total * 0.98 else "mixed"   # 0.98: "all of it" is not always exact

    def accelerator(self, probe_model: str = "") -> dict:
        """Where does a local Ollama model run: "cpu", "gpu", "mixed" or "unknown"?

        Used to warn before a long generation on a CPU. Only Ollama has an answer, so every
        other provider returns `{"accelerator": None}` (nothing to say).

        It is always a measurement and never a guess. Ollama's `/api/ps` reports where each
        loaded model lives. On a first run, or after Ollama has unloaded everything, nothing
        is loaded and there is nothing to read; then `probe_model` (the small embedding model
        the app uses anyway) is loaded with a one-word embedding, which takes well under a
        second, and `/api/ps` is read again. The URL is deliberately not used to guess:
        the "bundled" URL setting can point at the container (CPU) or at a native Ollama on
        the host (often a GPU), and only the server knows. If Ollama cannot be reached, the
        model cannot be loaded, or the answer is not understood, nothing is claimed
        ("unknown"), so a wrong warning is never shown.
        """
        if self.provider != "ollama":
            return {"accelerator": None}
        unknown = {"accelerator": "unknown"}
        loaded = self._ollama_loaded_models()
        if loaded is None:
            return unknown
        if not loaded and probe_model:
            try:
                r = httpx.post(f"{self.ollama_url}/api/embed", timeout=15.0,
                               headers=self._ollama_headers(),
                               json={"model": probe_model, "input": "x"})
                r.raise_for_status()
            except Exception:  # noqa: BLE001 — not pulled, unreachable, or refused
                return unknown
            loaded = self._ollama_loaded_models()
        where = self._placement(loaded) if loaded else None
        return {"accelerator": where or "unknown"}

    def ping(self) -> dict:
        """Active check: do a tiny JSON round-trip (used by the 'test' button)."""
        d = self.chat_json("You are a health check. Respond with a valid JSON object.", 'Return {"ok": true} in JSON format.', num_ctx=512, max_tokens=50)
        out = {"ok": bool(d.get("ok", True)), "provider": self.provider, "model": self.model}
        # For Ollama, also report which models the reached instance has, so the UI can
        # confirm what it connected to (bundled container vs. a native install).
        if self.provider == "ollama":
            try:
                t = httpx.get(f"{self.ollama_url}/api/tags", timeout=10.0, headers=self._ollama_headers())
                t.raise_for_status()
                out["models"] = [m.get("name") for m in t.json().get("models", []) if m.get("name")]
            except Exception:  # noqa: BLE001
                pass
        return out


def _extract_json(text: str) -> str:
    """Hosted models sometimes wrap JSON in prose/fences; salvage the object."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):] if "{" in t else t
    a, b = t.find("{"), t.rfind("}")
    return t[a:b + 1] if a != -1 and b != -1 and b > a else t
