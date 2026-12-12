import pytest

from job_matching.application.ports import Prompt


def test_text_prompt_renders_variables():
    prompt = Prompt(name="p", version=1, template="Hello {{ who }}, {{who}}")
    assert prompt.render(who="team") == "Hello team, team"


def test_chat_prompt_renders_each_message():
    prompt = Prompt(
        name="p",
        version=2,
        template=(
            {"role": "system", "content": "Role {{role}}"},
            {"role": "user", "content": "plain"},
        ),
    )
    assert prompt.render(role="r") == [
        {"role": "system", "content": "Role r"},
        {"role": "user", "content": "plain"},
    ]


def test_missing_variable_is_an_error():
    with pytest.raises(KeyError):
        Prompt(name="p", version=1, template="{{missing}}").render()
