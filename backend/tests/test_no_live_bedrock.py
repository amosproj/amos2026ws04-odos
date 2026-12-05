"""The test suite cannot reach the live Bedrock API, even when the shell exported the developer's .env."""

import os

import pytest

from conftest import LIVE_SETTINGS, LiveAwsRequestBlocked
from odos.llm.bedrock import BedrockClient, BedrockConfig


def test_shell_credentials_and_bedrock_settings_are_removed():
    assert not [name for name in LIVE_SETTINGS if name in os.environ]
    assert not [name for name in os.environ if name.startswith("ODOS_BEDROCK_")]
    assert not os.path.exists(os.environ["AWS_SHARED_CREDENTIALS_FILE"])


def test_a_real_client_with_a_key_cannot_send_a_request(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "not-a-real-key")
    client = BedrockClient(BedrockConfig(max_attempts=1))
    with pytest.raises(LiveAwsRequestBlocked):
        client.converse("system", "user")
