"""Agent factory over the Deep Agents SDK (optional extra ``deep-agents``).

The SDK adds its own todo, file system, shell and subagent tools; the
explorer's ``ExplorationGuard`` hides and refuses all of them, so the agent can
only use the read-only document tools. The SDK keeps file state in agent state
by default (no disk), and no backend, skills or memory paths are passed here.

``deepagents`` is imported when the factory is built, so the rest of the
package and the offline tests run without the extra installed.
"""

from langchain_core.language_models import BaseChatModel

from job_matching.infrastructure.deep_agents.explorer import AgentFactory, AgentSpec

INSTALL_HINT = "Deep Agents SDK is not installed: uv sync --extra deep-agents"


def deep_agent_factory(model: BaseChatModel) -> AgentFactory:
    """Build agents with ``deepagents.create_deep_agent`` and the given model."""
    try:
        from deepagents import create_deep_agent
    except ImportError as error:
        raise RuntimeError(INSTALL_HINT) from error

    def build(spec: AgentSpec):
        return create_deep_agent(
            model=model,
            tools=list(spec.tools),
            system_prompt=spec.system_prompt,
            middleware=list(spec.middleware),
            response_format=spec.response_format,
        )

    return build
