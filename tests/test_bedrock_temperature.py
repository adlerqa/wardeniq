"""Bedrock: models that reject `temperature` (Claude 4.7 and later) still work.

The first ValidationException about temperature drops the parameter, remembers the
model, and retries once; later calls for that model never send it. Any other error,
or a model that rejects something else, is raised unchanged.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../app"))
sys.path.insert(0, APP_DIR)

import llm as llm_module  # noqa: E402
from llm import LLM  # noqa: E402

OK = {"output": {"message": {"content": [{"text": '{"ok": true}'}]}}, "usage": {}}


def _error(message, code="ValidationException"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "Converse")


@pytest.fixture(autouse=True)
def fresh_memory(monkeypatch):
    monkeypatch.setattr(llm_module, "_NO_CUSTOM_TEMPERATURE", set())


def _run(converse_side_effect, model="us.anthropic.claude-opus-5-5-v1:0", calls=1):
    session = MagicMock()
    converse = session.client.return_value.converse
    converse.side_effect = converse_side_effect
    client = LLM(provider="bedrock", model=model, region="us-east-1")
    with patch("boto3.session.Session", return_value=session):
        results = [client._raw_chat("system", "user", 8192, 0.2, 100) for _ in range(calls)]
    return converse, results


def _sent_temperatures(converse):
    return ["temperature" in c.kwargs["inferenceConfig"] for c in converse.call_args_list]


def test_a_model_that_accepts_temperature_gets_it():
    converse, results = _run([OK])
    assert _sent_temperatures(converse) == [True]
    assert converse.call_args.kwargs["inferenceConfig"]["temperature"] == 0.2
    assert results == ['{"ok": true}']


def test_a_temperature_rejection_retries_once_without_it_and_is_remembered():
    rejection = _error("temperature: this model does not support a non-default value")
    converse, results = _run([rejection, OK, OK], calls=2)
    # 1st call: sent, rejected, retried without. 2nd call: never sent.
    assert _sent_temperatures(converse) == [True, False, False]
    assert results == ['{"ok": true}', '{"ok": true}']


def test_other_validation_errors_are_raised_unchanged():
    with pytest.raises(ClientError):
        _run([_error("The provided model identifier is invalid.")])
    assert llm_module._NO_CUSTOM_TEMPERATURE == set()


def test_non_validation_errors_mentioning_temperature_are_raised():
    with pytest.raises(ClientError):
        _run([_error("temperature throttled", code="ThrottlingException")])
    assert llm_module._NO_CUSTOM_TEMPERATURE == set()
