"""The benchmark runners' --think option.

Reasoning models (qwen3.x, gpt-oss, granite4.x) think before they answer, which can eat the
output budget or slow a run a lot. --think chooses what the runner tells Ollama. The default must
send nothing, so every earlier result and the app's own behaviour stay exactly as they were.
"""
import argparse
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_runner():
    for p in (str(ROOT), str(ROOT / "app"), str(ROOT / "scripts")):
        if p not in sys.path:
            sys.path.insert(0, p)
    spec = importlib.util.spec_from_file_location("eval_generation_think", ROOT / "scripts" / "eval_generation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


runner = _load_runner()


class _Fake:
    def __init__(self):
        self.calls = []

    def post(self, url, *args, **kwargs):
        self.calls.append((url, kwargs.get("json")))

        class R:
            def json(self):
                return {}
        return R()


@pytest.fixture(autouse=True)
def _reset_think():
    runner.set_think("default")
    yield
    runner.set_think("default")


def _chat_body():
    fake = _Fake()
    runner._HttpxWithSeed(fake, 1).post("http://o/api/chat", json={"options": {}})
    return fake.calls[0][1]


def test_default_sends_no_think_field():
    assert runner.think_mode() == "default"
    assert "think" not in _chat_body()


def test_off_sends_false():
    runner.set_think("off")
    assert runner.think_mode() == "off"
    assert _chat_body()["think"] is False


@pytest.mark.parametrize("level", ["low", "medium", "high"])
def test_levels_are_sent_as_strings(level):
    runner.set_think(level)
    assert _chat_body()["think"] == level


def test_non_chat_requests_are_left_alone():
    runner.set_think("off")
    fake = _Fake()
    runner._HttpxWithSeed(fake, 1).post("http://o/api/embeddings", json={"prompt": "x"})
    assert fake.calls[0][1] == {"prompt": "x"}


def test_unknown_mode_is_rejected():
    with pytest.raises(argparse.ArgumentTypeError):
        runner.parse_think("maybe")


@pytest.mark.parametrize("script", ["eval_generation.py", "eval_pr_coverage.py", "eval_code_analysis.py"])
def test_every_runner_accepts_the_flag_and_records_it(script):
    text = (ROOT / "scripts" / script).read_text()
    assert "--think" in text
    assert "think_mode()" in text
