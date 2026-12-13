"""OpenAI chat model construction. No request leaves the process."""

import pytest
from pydantic import BaseModel

from job_matching.infrastructure.llm.openai_chat import build_openai_chat_model


class Answer(BaseModel):
    grade: int


def model(**overrides):
    values = dict(model="gpt-6-luna", reasoning_effort="medium", api_key="sk-test")
    return build_openai_chat_model(**{**values, **overrides})


def payload(chat) -> dict:
    structured = chat.with_structured_output(Answer)
    return chat._get_request_payload([("user", "질문")], **structured.first.kwargs)


def test_request_uses_the_responses_api_with_reasoning_effort():
    sent = payload(model())
    assert sent["model"] == "gpt-6-luna"
    assert sent["reasoning"] == {"effort": "medium"}
    assert sent["store"] is False
    assert "input" in sent  # Responses API, not chat messages
    assert sent["text_format"] is Answer  # structured output as a JSON schema


def test_sdk_retries_are_off_and_the_key_is_hidden():
    chat = model(timeout_seconds=30)
    assert chat.max_retries == 0
    assert chat.request_timeout == 30
    assert "sk-test" not in repr(chat)


def test_unknown_reasoning_effort_is_refused():
    with pytest.raises(ValueError):
        model(reasoning_effort="extreme")
