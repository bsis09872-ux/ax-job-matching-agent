"""Ports: what the application needs from the outside world.

Infrastructure adapters implement these protocols and wiring.py injects them.
Graph nodes and use cases depend on these protocols, never on SDK clients.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from job_matching.application.deep_agent import EvidenceFindings, EvidenceRequest
from job_matching.domain.state import SalaryCheck

_VARIABLE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


@dataclass(frozen=True)
class PolicyDocument:
    """A private policy document before domain validation.

    The shape is defined by domain models (model_validate); only the values are
    private. ``version`` identifies the exact content for reproducibility.
    """

    name: str
    data: Mapping[str, Any]
    version: str


class PolicyProvider(Protocol):
    def load(self, name: str) -> PolicyDocument: ...


@dataclass(frozen=True)
class Prompt:
    """A managed prompt. Text lives in Langfuse, never in this repository."""

    name: str
    version: int
    template: str | tuple[Mapping[str, str], ...]
    config: Mapping[str, Any] = field(default_factory=dict)

    def render(self, **variables: str) -> str | list[dict[str, str]]:
        """Fill ``{{name}}`` placeholders; a missing variable is an error."""

        def fill(text: str) -> str:
            def replace(match: re.Match[str]) -> str:
                key = match.group(1)
                if key not in variables:
                    raise KeyError(f"Prompt {self.name!r} needs variable {key!r}")
                return variables[key]

            return _VARIABLE.sub(replace, text)

        if isinstance(self.template, str):
            return fill(self.template)
        return [
            {**message, "content": fill(message["content"])}
            for message in self.template
        ]


class PromptProvider(Protocol):
    def get(self, name: str) -> Prompt: ...


class EvidenceExplorer(Protocol):
    """Optional Deep Agent boundary. See application/deep_agent.py."""

    async def explore(self, request: EvidenceRequest) -> EvidenceFindings: ...


class SalaryReference(Protocol):
    """Salary reference (WBS 4.1), for interview context only.

    Follows the existing contract of domain.salary_band: the MCP tool returns
    ``salary_band(years, base_pay).model_dump()`` and the caller restores it with
    ``SalaryCheck.model_validate``. Never used for scores, ranking or selection.
    """

    async def salary_band(self, years: float, base_pay: int) -> SalaryCheck: ...


@dataclass(frozen=True)
class NotionStatus:
    """Which integration answered and whether it can open the target database."""

    integration: str
    target_accessible: bool


class NotionWorkspace(Protocol):
    """Read-only view of the Notion card database (WBS 4.4).

    The environment (dev or prod) is chosen when the adapter is built; callers
    never see tokens or database IDs. Card writing is a separate port, added
    after the card schema is agreed.
    """

    async def check_connection(self) -> NotionStatus: ...

    async def describe_target(self) -> dict[str, str]:
        """Property name -> Notion property type of the target data source."""
        ...
