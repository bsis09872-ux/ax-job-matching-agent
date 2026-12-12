"""PromptProvider backed by Langfuse Prompt Management.

Prompt text is managed only in Langfuse. There is deliberately no local
fallback text: a prompt that cannot be fetched stops the node instead of
silently running with an unreviewed prompt.
"""

from collections.abc import Mapping
from typing import Any, Protocol

from job_matching.application.ports import Prompt
from job_matching.shared.errors import PromptUnavailable


class _PromptClient(Protocol):
    def get_prompt(self, name: str, *, label: str | None = None) -> Any: ...


class LangfusePromptProvider:
    def __init__(self, client: _PromptClient, label: str) -> None:
        self._client = client
        self._label = label

    def get(self, name: str) -> Prompt:
        try:
            managed = self._client.get_prompt(name, label=self._label)
        except Exception as exc:  # SDK raises several transport/API error types
            raise PromptUnavailable(
                f"Prompt {name!r} with label {self._label!r} is unavailable"
            ) from exc
        if getattr(managed, "is_fallback", False):
            raise PromptUnavailable(f"Prompt {name!r} resolved to a fallback")
        return Prompt(
            name=name,
            version=int(managed.version),
            template=_template(name, managed.prompt),
            config=dict(managed.config or {}),
        )


def _template(name: str, raw: Any) -> str | tuple[Mapping[str, str], ...]:
    if isinstance(raw, str):
        return raw
    messages = []
    for message in raw:
        if message.get("type", "message") != "message":
            raise PromptUnavailable(f"Prompt {name!r} uses unsupported placeholders")
        messages.append({"role": message["role"], "content": message["content"]})
    return tuple(messages)
