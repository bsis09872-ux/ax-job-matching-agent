from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from job_matching.infrastructure.langfuse.prompts import LangfusePromptProvider
from job_matching.shared.errors import PromptUnavailable


def managed(prompt, version=3, config=None, is_fallback=False):
    return SimpleNamespace(
        prompt=prompt, version=version, config=config, is_fallback=is_fallback
    )


def test_text_prompt_is_fetched_with_label():
    client = Mock()
    client.get_prompt.return_value = managed("Hi {{x}}", config={"model": "m"})
    prompt = LangfusePromptProvider(client, "staging").get("evaluator")
    client.get_prompt.assert_called_once_with("evaluator", label="staging")
    assert (prompt.name, prompt.version, prompt.template) == (
        "evaluator",
        3,
        "Hi {{x}}",
    )
    assert prompt.config == {"model": "m"}


def test_chat_prompt_messages_are_kept():
    client = Mock()
    client.get_prompt.return_value = managed(
        [{"type": "message", "role": "system", "content": "c"}]
    )
    prompt = LangfusePromptProvider(client, "production").get("p")
    assert prompt.template == ({"role": "system", "content": "c"},)


def test_placeholders_are_rejected():
    client = Mock()
    client.get_prompt.return_value = managed([{"type": "placeholder", "name": "h"}])
    with pytest.raises(PromptUnavailable):
        LangfusePromptProvider(client, "production").get("p")


def test_fetch_failure_and_fallback_are_errors():
    failing = Mock()
    failing.get_prompt.side_effect = RuntimeError("boom")
    with pytest.raises(PromptUnavailable):
        LangfusePromptProvider(failing, "production").get("p")

    fallback = Mock()
    fallback.get_prompt.return_value = managed("x", is_fallback=True)
    with pytest.raises(PromptUnavailable):
        LangfusePromptProvider(fallback, "production").get("p")
