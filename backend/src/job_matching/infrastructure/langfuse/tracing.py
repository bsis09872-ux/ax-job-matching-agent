"""RunTracer backed by the Langfuse LangChain callback handler (metadata only).

What reaches Langfuse: observation names (graph node and runnable names),
timings, the observation type and level, model name and parameters, token
usage (Langfuse computes the cost from model and usage), the error *type*,
and the allowlisted metadata keys below. What never does: inputs, outputs,
prompt-filled text, model answers, error messages, any other metadata.

Three independent guards, so a gap in one is covered by the next:

1. ``PrivateCallbackHandler`` replaces error messages with the error type
   before the SDK sees them (the message also becomes the OTel span status).
2. ``scrub`` (the SDK ``mask`` hook) runs when an observation is created and
   drops input and output, keeping only allowlisted metadata.
3. ``restrict_export`` (the SDK ``mask_otel_spans`` hook) runs right before
   export and deletes every span attribute that is not on the allowlist. If it
   ever raises, the SDK drops the whole batch instead of sending it.

Prompts are not touched here: prompt text stays in Langfuse and is read only
by infrastructure/langfuse/prompts.py. Nothing in this module creates,
updates or registers a prompt.
"""

import re
from collections.abc import Callable, Mapping
from typing import Any

from langchain_core.messages import ToolMessage
from langfuse.langchain import CallbackHandler
from langfuse.types import (
    MaskOtelSpansParams,
    MaskOtelSpansResult,
    OtelSpanPatch,
)

from job_matching.application.tracing import TraceRun

# Metadata keys that may be sent. Values must be short scalars.
METADATA_KEYS = frozenset(
    {
        # Set by the run tracer from TraceRun (opaque IDs only).
        "use_case",
        "posting_id",
        "batch_id",
        # Set by LangGraph / LangChain.
        "langgraph_node",
        "langgraph_step",
        "ls_provider",
        "ls_model_name",
        "ls_model_type",
        # Set by the Langfuse handler on the root observation.
        "is_langchain_root",
        # Reserved for linking a generation to a managed prompt by name/version.
        "prompt_name",
        "prompt_version",
    }
)

# Span attributes that may be exported, besides allowlisted metadata.
EXPORT_ATTRIBUTES = frozenset(
    {
        "langfuse.observation.type",
        "langfuse.observation.level",
        "langfuse.observation.model.name",
        "langfuse.observation.model.parameters",
        "langfuse.observation.usage_details",
        "langfuse.observation.cost_details",
        "langfuse.observation.completion_start_time",
        "langfuse.observation.prompt.name",
        "langfuse.observation.prompt.version",
        "langfuse.trace.name",
        "langfuse.trace.tags",
        "session.id",
        "langfuse.environment",
        "langfuse.release",
        "langfuse.version",
        "langfuse.internal.as_root",
        "langfuse.internal.is_app_root",
    }
)
STATUS_MESSAGE = "langfuse.observation.status_message"
METADATA_PREFIXES = ("langfuse.trace.metadata.", "langfuse.observation.metadata.")
MAX_VALUE_LENGTH = 200
# An error type name such as "ValidationError" or "RetryExhausted".
_ERROR_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,99}")
TAG = "job-matching"


def _short_scalar(value: Any) -> bool:
    if isinstance(value, str):
        return len(value) <= MAX_VALUE_LENGTH
    return isinstance(value, bool | int | float)


def scrub(*, data: Any, **_: Any) -> Any:
    """SDK ``mask`` hook: applied to input, output and metadata alike.

    A mapping keeps only allowlisted keys with short scalar values; anything
    else (text, messages, lists, models) becomes None and is not recorded.
    Input and output are dropped entirely again at export.
    """
    if isinstance(data, Mapping):
        kept = {
            key: value
            for key, value in data.items()
            if key in METADATA_KEYS and _short_scalar(value)
        }
        return kept or None
    return None


def _exportable(key: str, value: Any) -> bool:
    if key in EXPORT_ATTRIBUTES:
        return True
    if key == STATUS_MESSAGE:
        return isinstance(value, str) and _ERROR_TYPE.fullmatch(value) is not None
    for prefix in METADATA_PREFIXES:
        if key.startswith(prefix):
            return key[len(prefix) :] in METADATA_KEYS and _short_scalar(value)
    return False


def restrict_export(*, params: MaskOtelSpansParams) -> MaskOtelSpansResult:
    """SDK ``mask_otel_spans`` hook: delete every attribute not on the allowlist."""
    patches: dict = {}
    for identifier, span in params.spans.items():
        drop = tuple(
            key for key, value in span.attributes.items() if not _exportable(key, value)
        )
        if drop:
            patches[identifier] = OtelSpanPatch(delete_attributes=drop)
    return MaskOtelSpansResult(span_patches=patches)


class PrivateCallbackHandler(CallbackHandler):
    """The SDK handler, with error messages reduced to the error type.

    Error text can quote applicant documents or model answers, and the SDK
    puts it both in the status message and in the OTel span status, which the
    export hook cannot change. So it is replaced here, before it is recorded.
    """

    def _get_error_level_and_status_message(self, error: BaseException) -> Any:
        level, _message = super()._get_error_level_and_status_message(error)
        return level, type(error).__name__

    def on_tool_end(self, output: Any, **kwargs: Any) -> Any:
        # A failed tool reports its error text as content; keep only the status.
        if isinstance(output, ToolMessage) and output.status == "error":
            output = output.model_copy(update={"content": "ToolError"})
        return super().on_tool_end(output, **kwargs)


class LangfuseRunTracer:
    """RunTracer that attaches one private callback handler per invocation."""

    def __init__(self, public_key: str, flush: Callable[[], None]) -> None:
        self._public_key = public_key
        self._flush = flush

    def run_config(self, run: TraceRun) -> Mapping[str, Any]:
        return {
            "callbacks": [PrivateCallbackHandler(public_key=self._public_key)],
            "run_name": f"{TAG}.{run.use_case}",
            "metadata": {
                # One Langfuse session per batch thread groups start and resumes.
                "langfuse_session_id": run.thread_id,
                "langfuse_tags": [TAG, run.use_case],
                # Stable trace name for the tracing table, dashboards and evaluators.
                "langfuse_trace_name": f"{TAG}.{run.use_case}",
                "use_case": run.use_case,
                "posting_id": run.posting_id,
                "batch_id": run.batch_id,
            },
        }

    def flush(self) -> None:
        self._flush()
