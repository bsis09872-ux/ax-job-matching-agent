"""The one Langfuse client of a process, built with the privacy hooks installed.

The SDK keeps one set of resources (exporter, masks) per public key and the
first client built for a key decides them; later clients silently share them.
So prompts and tracing must use the client built here, and it must be built
before any other Langfuse client. ``langfuse_run_tracer`` checks that the
hooks really are the active ones and refuses to trace otherwise.

Building a client sends nothing. Credentials and the host come from the SDK's
own variables (LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL).
"""

import os
from typing import Any

from langfuse import Langfuse
from langfuse.span_filter import is_langfuse_span

from job_matching.infrastructure.langfuse.tracing import (
    LangfuseRunTracer,
    restrict_export,
    scrub,
)
from job_matching.shared.errors import ConfigurationError

MEDIA_UPLOAD = "LANGFUSE_MEDIA_UPLOAD_ENABLED"


def private_langfuse_client(
    *, tracing: bool, tracer_provider: Any = None, span_exporter: Any = None
) -> Langfuse:
    """A Langfuse client for prompts and, when ``tracing`` is True, run tracing.

    With ``tracing`` False the client only reads prompts: no tracer, no
    exporter. With ``tracing`` True the SDK's media upload must be switched
    off (``LANGFUSE_MEDIA_UPLOAD_ENABLED=false``), because the SDK looks for
    embedded files in inputs before the mask hook runs. ``tracer_provider``
    and ``span_exporter`` are for tests; production uses the SDK defaults.
    """
    if tracing and os.environ.get(MEDIA_UPLOAD, "").strip().lower() not in {
        "false",
        "0",
    }:
        raise ConfigurationError(f"{MEDIA_UPLOAD}=false is required for tracing")
    return Langfuse(
        tracing_enabled=tracing,
        mask=scrub,
        mask_otel_spans=restrict_export,
        # Only spans the Langfuse SDK itself creates; other OTel spans stay local.
        should_export_span=is_langfuse_span,
        tracer_provider=tracer_provider,
        span_exporter=span_exporter,
    )


def langfuse_run_tracer(client: Langfuse) -> LangfuseRunTracer:
    """A RunTracer over ``client``, after checking the privacy hooks are active."""
    # The SDK exposes no public accessor for these, so the check reads them
    # directly; a changed SDK fails here instead of tracing without the hooks.
    resources = getattr(client, "_resources", None)
    if resources is None:
        raise ConfigurationError(
            "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are required for tracing"
        )
    if not getattr(client, "_tracing_enabled", False) or not resources.tracing_enabled:
        raise ConfigurationError(
            "Tracing is enabled but the Langfuse client has tracing off "
            "(LANGFUSE_TRACING_ENABLED=false, or a client built without tracing)"
        )
    if (
        resources.mask is not scrub
        or resources.mask_otel_spans is not restrict_export
        or resources.should_export_span is not is_langfuse_span
    ):
        raise ConfigurationError(
            "Another Langfuse client was built first without the privacy hooks; "
            "build every client with private_langfuse_client"
        )
    return LangfuseRunTracer(resources.public_key, client.flush)
