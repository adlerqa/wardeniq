"""A local OpenAI-compatible server needs no API key.

llama.cpp's server, LM Studio, vLLM and Docker Model Runner all speak the OpenAI API and
accept requests with no key. wardenIQ built the header as f"Bearer {api_key}" even when the key
was empty, and httpx refuses "Bearer " (nothing after the space) as an illegal header value,
so choosing "OpenAI-compatible" for such a server failed before a request was sent. The header
is now added only when a key exists, for both the chat model and the embedding model.
"""
import os
import sys
from unittest.mock import MagicMock, patch

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../app"))
sys.path.insert(0, APP_DIR)

from embeddings import Embedder  # noqa: E402
from llm import LLM  # noqa: E402


def chat_reply():
    r = MagicMock(status_code=200, text="")
    r.json.return_value = {"choices": [{"message": {"content": '{"ok": true}'}}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
    return r


def embed_reply():
    r = MagicMock(status_code=200, text="")
    r.json.return_value = {"data": [{"embedding": [0.1, 0.2]}], "usage": {"prompt_tokens": 1}}
    return r


def test_chat_without_key_sends_no_authorization_header():
    llm = LLM(provider="openai-compatible", model="m", api_key="", base_url="http://localhost:8080")
    with patch("llm.httpx.post", return_value=chat_reply()) as post:
        assert llm.chat_json("sys", "user") == {"ok": True}
    headers = post.call_args.kwargs["headers"]
    assert "Authorization" not in headers
    assert headers["Content-Type"] == "application/json"
    assert post.call_args.args[0] == "http://localhost:8080/v1/chat/completions"


def test_chat_with_key_still_sends_bearer_token():
    llm = LLM(provider="openai-compatible", model="m", api_key="sk-test", base_url="http://x")
    with patch("llm.httpx.post", return_value=chat_reply()) as post:
        llm.chat_json("sys", "user")
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer sk-test"


def test_hosted_provider_with_key_is_unchanged():
    llm = LLM(provider="openai", model="gpt-4o-mini", api_key="sk-live")
    with patch("llm.httpx.post", return_value=chat_reply()) as post:
        llm.chat_json("sys", "user")
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer sk-live"


def test_embedding_without_key_sends_no_authorization_header():
    emb = Embedder(provider="openai-compatible", model="m", api_key="", base_url="http://localhost:8080")
    with patch("embeddings.httpx.post", return_value=embed_reply()) as post:
        assert emb._embed_openai("hello") == [0.1, 0.2]
    assert "Authorization" not in post.call_args.kwargs["headers"]


def test_embedding_with_key_still_sends_bearer_token():
    emb = Embedder(provider="openai-compatible", model="m", api_key="sk-test", base_url="http://x")
    with patch("embeddings.httpx.post", return_value=embed_reply()) as post:
        emb._embed_openai("hello")
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer sk-test"
