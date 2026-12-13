"""Run tracing port: what a use case asks of an observability backend.

A tracer adds keys (callbacks, metadata, run name) to the RunnableConfig of one
graph invocation and flushes when the invocation ends. The application never
sees the tracing SDK; infrastructure/langfuse/tracing.py implements this and
wiring.py decides whether it is used. Tracing is off unless wiring turns it on.

Only metadata may leave the process: the adapter, not the caller, is
responsible for dropping inputs, outputs and error messages.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

UseCase = Literal["start_batch", "resume_batch", "retry_publishing", "refresh_salary"]


@dataclass(frozen=True)
class TraceRun:
    """Identifies one graph invocation. Every value is an opaque, non-personal ID."""

    use_case: UseCase
    posting_id: str
    batch_id: str
    thread_id: str


class RunTracer(Protocol):
    def run_config(self, run: TraceRun) -> Mapping[str, Any]:
        """Extra RunnableConfig keys for one invocation; empty when not tracing."""
        ...

    def flush(self) -> None:
        """Send what was recorded. Blocking; never raises on transport failure."""
        ...


class NoTracing:
    """The default: nothing is recorded and nothing is sent."""

    def run_config(self, run: TraceRun) -> Mapping[str, Any]:
        return {}

    def flush(self) -> None:
        return None


NO_TRACING = NoTracing()


def with_tracing(config: Mapping[str, Any], extra: Mapping[str, Any]) -> dict:
    """``config`` plus a tracer's keys; callbacks, tags and metadata are merged.

    ``configurable`` (thread_id) and other base keys are never overridden.
    """
    merged = dict(config)
    for key, value in extra.items():
        if key == "callbacks":
            merged["callbacks"] = [*merged.get("callbacks", []), *value]
        elif key == "tags":
            merged["tags"] = [*merged.get("tags", []), *value]
        elif key == "metadata":
            merged["metadata"] = {**value, **merged.get("metadata", {})}
        elif key not in merged:
            merged[key] = value
    return merged
