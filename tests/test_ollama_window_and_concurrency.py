"""A local Ollama model must not lose generation calls to its window or its queue.

Found in a benchmark of qwen3:4b-instruct run through the real app (2026-12-02/03):
  * four calls were refused by Ollama ("request exceeds the available context size (8192
    tokens)", prompts of 9,867 to 10,478 tokens) and the second generation layer produced no
    edge cases;
  * the app ran three generation calls at once against an Ollama that answers one at a time,
    so the calls at the back of the queue hit the 180 s timeout (27 failed attempts).

Pinned here:
  * a prompt that fits in the window keeps exactly the window it had
  * a prompt that does not fit gets the next 4096-token step that holds it, never above
    OLLAMA_AUTO_NUM_CTX_MAX, and growth can be switched off
  * the call sends that window to Ollama
  * generation runs one call at a time for local Ollama and three for hosted providers, and
    TESTGEN_WORKER_CONCURRENCY still overrides both
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../app"))
sys.path.insert(0, APP_DIR)

import llm as llm_module  # noqa: E402
import testgen.service as svc  # noqa: E402
from llm import LLM, ollama_window  # noqa: E402


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    monkeypatch.setattr(llm_module, "OLLAMA_MAX_NUM_CTX", 8192)
    monkeypatch.setattr(llm_module, "OLLAMA_AUTO_NUM_CTX_MAX", 16384)


def chars_for_tokens(tokens):
    """A prompt whose size the estimate reads as about `tokens` tokens."""
    return "x" * int((tokens - llm_module._PROMPT_OVERHEAD_TOKENS) * llm_module._CHARS_PER_TOKEN)


class TestWindowSize:
    def test_a_short_prompt_keeps_the_requested_window(self):
        assert ollama_window("s", "u", 8192) == 8192
        assert ollama_window("s", "u", None) == 8192

    def test_a_smaller_requested_window_is_kept(self):
        assert ollama_window("s", "u", 2048) == 2048

    def test_a_prompt_just_inside_the_window_is_not_grown(self):
        assert ollama_window("", chars_for_tokens(8000), 8192) == 8192

    def test_the_measured_prompts_from_the_benchmark_fit_after_growth(self):
        # 37,646 characters were 9,597 tokens and 41,000 or so were 10,478: both must now fit.
        for chars, real_tokens in ((37646, 9597), (38800, 9910), (41100, 10478)):
            window = ollama_window("", "x" * chars, 8192)
            assert window >= real_tokens, (chars, window)
            assert window <= 16384

    def test_growth_is_in_steps_of_4096(self):
        for tokens in (9000, 10500, 12500, 15000):
            assert ollama_window("", chars_for_tokens(tokens), 8192) % 4096 == 0

    def test_growth_stops_at_the_limit(self):
        assert ollama_window("", chars_for_tokens(40000), 8192) == 16384

    def test_a_lower_limit_stops_growth_earlier(self, monkeypatch):
        monkeypatch.setattr(llm_module, "OLLAMA_AUTO_NUM_CTX_MAX", 12288)
        assert ollama_window("", chars_for_tokens(40000), 8192) == 12288

    @pytest.mark.parametrize("limit", [0, 8192, 4096])
    def test_growth_can_be_switched_off(self, monkeypatch, limit):
        monkeypatch.setattr(llm_module, "OLLAMA_AUTO_NUM_CTX_MAX", limit)
        assert ollama_window("", chars_for_tokens(40000), 8192) == 8192

    def test_the_old_ceiling_still_holds_for_a_short_prompt(self):
        assert ollama_window("s", "u", 99999) == 8192

    def test_a_raised_ceiling_is_respected(self, monkeypatch):
        monkeypatch.setattr(llm_module, "OLLAMA_MAX_NUM_CTX", 32768)
        monkeypatch.setattr(llm_module, "OLLAMA_AUTO_NUM_CTX_MAX", 16384)
        # The ceiling is already above the growth limit: the window is the plain capped one.
        assert ollama_window("s", "u", 32768) == 32768


class TestWhatIsSent:
    @staticmethod
    def sent_ctx(user):
        reply = MagicMock(status_code=200, text="")
        reply.json.return_value = {"message": {"content": "{}"}, "prompt_eval_count": 1, "eval_count": 1}
        with patch("httpx.post", return_value=reply) as post:
            LLM(provider="ollama", model="qwen3:4b-instruct-2507-q4_K_M")._raw_chat(
                "system", user, 8192, 0.1, 1000)
        return post.call_args.kwargs["json"]["options"]["num_ctx"]

    def test_a_short_call_still_sends_8192(self):
        assert self.sent_ctx("hello") == 8192

    def test_an_oversized_call_sends_a_window_that_holds_it(self):
        assert self.sent_ctx("x" * 41100) >= 10478

    def test_other_providers_are_not_touched(self):
        reply = MagicMock(status_code=200, text="")
        reply.json.return_value = {"content": [{"text": "{}"}], "usage": {}}
        with patch("httpx.post", return_value=reply) as post:
            LLM(provider="anthropic", model="m", api_key="k")._raw_chat("s", "x" * 41100, 8192, 0.1, 100)
        assert "options" not in post.call_args.kwargs["json"]


class TestWorkerConcurrency:
    def test_local_ollama_runs_one_call_at_a_time(self, monkeypatch):
        monkeypatch.delenv("TESTGEN_WORKER_CONCURRENCY", raising=False)
        assert svc._worker_concurrency(True) == 1

    def test_hosted_providers_keep_three(self, monkeypatch):
        monkeypatch.delenv("TESTGEN_WORKER_CONCURRENCY", raising=False)
        assert svc._worker_concurrency(False) == 3

    @pytest.mark.parametrize("is_ollama", [True, False])
    def test_the_setting_overrides_either_default(self, monkeypatch, is_ollama):
        monkeypatch.setenv("TESTGEN_WORKER_CONCURRENCY", "4")
        assert svc._worker_concurrency(is_ollama) == 4

    @pytest.mark.parametrize("raw,expected", [("0", 1), ("-3", 1), ("99", 6)])
    def test_the_setting_is_held_to_one_through_six(self, monkeypatch, raw, expected):
        monkeypatch.setenv("TESTGEN_WORKER_CONCURRENCY", raw)
        assert svc._worker_concurrency(True) == expected

    @pytest.mark.parametrize("raw", ["", "many", "2.5"])
    def test_a_blank_or_invalid_setting_falls_back_to_the_default(self, monkeypatch, raw):
        monkeypatch.setenv("TESTGEN_WORKER_CONCURRENCY", raw)
        assert svc._worker_concurrency(True) == 1
        assert svc._worker_concurrency(False) == 3
