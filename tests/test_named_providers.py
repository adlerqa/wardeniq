"""DeepSeek and NVIDIA are named providers with a fixed endpoint, so users pick a model from a
short list instead of typing a URL. Both speak the OpenAI chat API, so they use the same
request path as OpenAI and Groq with their own default base URL.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../app"))
sys.path.insert(0, APP_DIR)

from llm import DEFAULT_BASE, LLM  # noqa: E402


def chat_reply():
    r = MagicMock(status_code=200, text="")
    r.json.return_value = {"choices": [{"message": {"content": '{"ok": true}'}}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
    return r


@pytest.mark.parametrize("provider, model, expected_url", [
    ("deepseek", "deepseek-flash", "https://api.deepseek.com/v1/chat/completions"),
    ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b",
     "https://integrate.api.nvidia.com/v1/chat/completions"),
])
def test_named_provider_uses_its_default_endpoint_and_bearer_key(provider, model, expected_url):
    llm = LLM(provider=provider, model=model, api_key="key-123")
    with patch("llm.httpx.post", return_value=chat_reply()) as post:
        assert llm.chat_json("sys", "user") == {"ok": True}
    assert post.call_args.args[0] == expected_url
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer key-123"
    # JSON mode is requested exactly as for the other hosted providers.
    assert post.call_args.kwargs["json"]["response_format"] == {"type": "json_object"}
    assert post.call_args.kwargs["json"]["model"] == model


def test_default_bases_have_no_trailing_slash_or_version_path():
    # wardenIQ appends /v1/chat/completions itself.
    for provider in ("deepseek", "nvidia"):
        base = DEFAULT_BASE[provider]
        assert base.startswith("https://") and not base.endswith("/") and "/v1" not in base


def test_llamacpp_needs_no_key_and_defaults_to_the_host_server():
    """llama.cpp's server runs on the user's computer: no key, no Authorization header, and
    the default address reaches the host from inside Docker."""
    llm = LLM(provider="llamacpp", model="unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M", api_key="")
    with patch("llm.httpx.post", return_value=chat_reply()) as post:
        assert llm.chat_json("sys", "user") == {"ok": True}
    assert post.call_args.args[0] == "http://host.docker.internal:8080/v1/chat/completions"
    assert "Authorization" not in post.call_args.kwargs["headers"]


def test_llamacpp_endpoint_can_be_overridden():
    llm = LLM(provider="llamacpp", model="m", api_key="", base_url="http://model-runner.docker.internal/engines")
    with patch("llm.httpx.post", return_value=chat_reply()) as post:
        llm.chat_json("sys", "user")
    assert post.call_args.args[0] == "http://model-runner.docker.internal/engines/v1/chat/completions"


@pytest.mark.parametrize("provider", ["llamacpp", "openai-compatible"])
def test_keyless_providers_report_healthy_without_a_key(provider):
    # health() used to require a key for every hosted provider, which made a working local
    # server show as unhealthy on the dashboard.
    assert LLM(provider=provider, model="m", api_key="", base_url="http://x").health()["ok"] is True
    assert LLM(provider=provider, model="", api_key="", base_url="http://x").health()["ok"] is False


def test_hosted_provider_without_a_key_is_still_unhealthy():
    assert LLM(provider="deepseek", model="deepseek-flash", api_key="").health()["ok"] is False
    assert LLM(provider="deepseek", model="deepseek-flash", api_key="k").health()["ok"] is True


def test_llamacpp_model_ids_are_priced_as_free_local_models():
    import usage
    price = usage.price_for("unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M", dict(usage.DEFAULT_PRICES))
    assert price == {"in": 0.0, "out": 0.0}


@pytest.mark.parametrize("provider, expected", [("llamacpp", 300.0), ("openai", 120.0), ("deepseek", 120.0)])
def test_default_timeout_gives_a_local_llamacpp_server_time_to_load_its_model(provider, expected):
    # In a real test the first request after the model was idle took longer than 120 s, so
    # pressing Save on a model that was not loaded yet timed out. Hosted providers keep 120 s.
    llm = LLM(provider=provider, model="m", api_key="k", base_url="http://x")
    with patch("llm.httpx.post", return_value=chat_reply()) as post, \
            patch("llm.LLM_TIMEOUT_SECONDS", None):
        llm.chat_json("sys", "user")
    assert post.call_args.kwargs["timeout"] == expected
