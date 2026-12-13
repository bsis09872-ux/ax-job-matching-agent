"""PDF text through KorDoc. Satisfies ``application.contracts.DocumentParser``.

KorDoc is a Node.js engine (npm ``kordoc``) driven by its Python SDK (PyPI
``kordoc``) over a resident worker process. uv installs only the SDK; the Node
runtime and the engine are deployment requirements (guides/kordoc-parser-guide.md).

Rules this adapter keeps:
- Errors carry fixed messages. Engine output, stderr, file paths and document
  text never go into an exception (``raise ... from None`` drops the cause).
- The bytes are written to a private temporary directory this adapter owns,
  parsed from there and removed in ``finally``; whatever survives a killed
  worker is removed with the whole directory on ``aclose``. The SDK's own
  ``parse_bytes`` is not used because it keeps its temp root until close.
- The worker gets a minimal environment (no credentials from this process) and
  ``KORDOC_OFFLINE=1``, so the engine never downloads models.
- Every request has a timeout; there is no unbounded wait.

Provisional (not agreed — see guides/kordoc-parser-guide.md §미결):
- ``output``: which text shape the graph receives. It has no default on purpose.
- ``ocr``: off unless set. The PoC found no text-layer resume that needed it.
- ``kind`` does not change parsing yet; both kinds are parsed the same way.
- A document KorDoc cannot read raises ``DocumentUnreadable``. A document it
  reads with no text returns ``""`` and the ledger's ``min_text_chars`` decides.
"""

import asyncio
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from kordoc import (
    AsyncKordocClient,
    KordocClient,
    KordocConfig,
    KordocError,
    KordocStartError,
    KordocTimeout,
)

from job_matching.domain.state import DocKind

OutputFormat = Literal["markdown", "plain", "paged"]
"""- markdown: KorDoc's markdown as is.
- plain: KorDoc's ``plain`` engine option. For the PoC PDFs it returned exactly
  the markdown string, so it is not a markdown stripper.
- paged: each page's markdown after a ``<!-- page N -->`` line."""

OcrMode = Literal["off", "auto", "force"]
_OCR_OPTION: dict[OcrMode, bool | str] = {"off": False, "auto": True, "force": "force"}

PAGE_MARKER = "<!-- page {n} -->"
MAX_BYTES = 20 * 1024 * 1024
_PDF_MAGIC = b"%PDF-"
_INPUT_NAME = "input.pdf"  # never the original file name

# Variables the Node worker needs to run on Windows, macOS and Linux. Anything
# else (API keys, tokens, database URLs) stays in this process.
_WORKER_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "LANG",
    "LC_ALL",
)


class ParserError(Exception):
    """Base class. Messages are fixed and never include provider or document text."""


class ParserUnavailable(ParserError):
    """Node.js or the KorDoc engine is missing, incompatible or did not start."""


class ParserTimeout(ParserError):
    """KorDoc did not answer within the configured timeout."""


class DocumentUnreadable(ParserError):
    """The input is not a PDF KorDoc can read."""


class ParserFailed(ParserError):
    """Any other KorDoc failure (worker crash, protocol error, closed client)."""


class _Client(Protocol):
    async def start(self) -> Any: ...
    async def parse(
        self, file: str, *, timeout: float | None, **options: Any
    ) -> Any: ...
    async def aclose(self) -> None: ...


@dataclass(frozen=True)
class KordocSettings:
    """Deployment settings. Paths are explicit: no PATH lookup, no KORDOC_* env."""

    node: Path  # node executable (Node.js 20+)
    cli: Path  # the engine's node_modules/kordoc/dist/cli.js
    output: OutputFormat  # provisional, no default: the team decides
    timeout_seconds: float  # per document, queue wait included
    start_timeout_seconds: float = 30.0
    max_workers: int = 1
    ocr: OcrMode = "off"
    max_bytes: int = MAX_BYTES

    def __post_init__(self) -> None:
        if self.output not in ("markdown", "plain", "paged"):
            raise ValueError("output must be markdown, plain or paged")
        if self.ocr not in _OCR_OPTION:
            raise ValueError("ocr must be off, auto or force")
        if not self.timeout_seconds > 0 or not self.start_timeout_seconds > 0:
            raise ValueError("timeouts must be positive")
        if self.max_workers < 1 or self.max_bytes < 1:
            raise ValueError("max_workers and max_bytes must be at least 1")


@dataclass(frozen=True)
class _IsolatedConfig(KordocConfig):
    """KordocConfig whose worker does not inherit this process's environment."""

    def environment(self) -> dict[str, str]:
        env = {k: v for k in _WORKER_ENV_KEYS if (v := os.environ.get(k))}
        env.update(self.env)
        return env


def worker_config(settings: KordocSettings, temp_dir: str) -> KordocConfig:
    return _IsolatedConfig(
        node=str(settings.node),
        cli=str(settings.cli),
        max_workers=settings.max_workers,
        request_timeout=settings.timeout_seconds,
        start_timeout=settings.start_timeout_seconds,
        env={"KORDOC_OFFLINE": "1"},
        temp_dir=temp_dir,
    )


class _ThreadedClient:
    """Use the SDK-owned loop when psycopg requires a Windows selector."""

    def __init__(self, config: KordocConfig) -> None:
        self._client = KordocClient(config)

    async def start(self) -> None:
        await asyncio.to_thread(self._client.start)

    async def parse(self, file: str, *, timeout: float | None, **options: Any) -> Any:
        return await asyncio.to_thread(
            self._client.parse, file, timeout=timeout, **options
        )

    async def aclose(self) -> None:
        await asyncio.to_thread(self._client.close)


def _client_for_loop(config: KordocConfig) -> _Client:
    if sys.platform == "win32" and isinstance(
        asyncio.get_running_loop(), asyncio.SelectorEventLoop
    ):
        return _ThreadedClient(config)
    return AsyncKordocClient(config)


class KordocParser:
    """``async with KordocParser(settings) as parser: text = await parser.parse(...)``.

    ``parse`` also starts the worker on first use; ``aclose`` stops it and
    removes the private temporary directory.
    """

    def __init__(
        self,
        settings: KordocSettings,
        *,
        client_factory: Callable[[KordocConfig], _Client] = _client_for_loop,
    ) -> None:
        self._settings = settings
        self._factory = client_factory
        self._client: _Client | None = None
        self._root: str | None = None
        self._lock = asyncio.Lock()
        self._closed = False

    async def __aenter__(self) -> "KordocParser":
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def start(self) -> None:
        async with self._lock:
            if self._closed:
                raise ParserFailed("KorDoc parser is closed")
            if self._client is not None:
                return
            s = self._settings
            if not (s.node.is_file() and s.cli.is_file()):
                raise ParserUnavailable("KorDoc runtime is not available")
            root = tempfile.mkdtemp(prefix="job-matching-kordoc-")
            client = self._factory(worker_config(s, root))
            try:
                await client.start()
            except BaseException as error:
                await _quietly_close(client)
                shutil.rmtree(root, ignore_errors=True)
                if isinstance(error, (KordocStartError, OSError)):
                    raise ParserUnavailable("KorDoc runtime is not available") from None
                if isinstance(error, KordocError):
                    raise ParserFailed("KorDoc worker did not start") from None
                raise
            self._client, self._root = client, root

    async def aclose(self) -> None:
        async with self._lock:
            self._closed = True
            client, self._client = self._client, None
            root, self._root = self._root, None
        if client is not None:
            await _quietly_close(client)
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)

    async def parse(self, data: bytes, *, kind: DocKind) -> str:
        del kind  # provisional: both kinds are parsed the same way
        s = self._settings
        if not isinstance(data, bytes | bytearray | memoryview):
            raise DocumentUnreadable("Document is not bytes")
        data = bytes(data)
        if not data or len(data) > s.max_bytes:
            raise DocumentUnreadable("Document is empty or too large")
        if _PDF_MAGIC not in data[:1024]:
            raise DocumentUnreadable("Document is not a PDF")
        await self.start()
        client, root = self._client, self._root
        if client is None or root is None:  # closed concurrently
            raise ParserFailed("KorDoc parser is closed")
        work = tempfile.mkdtemp(dir=root)
        try:
            path = os.path.join(work, _INPUT_NAME)
            with open(path, "xb") as f:
                f.write(data)
            try:
                result = await client.parse(
                    path,
                    timeout=s.timeout_seconds,
                    ocr=_OCR_OPTION[s.ocr],
                    plain=s.output == "plain",
                    images=False,
                )
            except KordocTimeout:
                raise ParserTimeout("KorDoc timed out") from None
            except KordocStartError:
                raise ParserUnavailable("KorDoc runtime is not available") from None
            except KordocError:
                raise ParserFailed("KorDoc failed") from None
        finally:
            # A killed worker on Windows may still hold the file for a moment;
            # what is left here goes with the root on aclose.
            shutil.rmtree(work, ignore_errors=True)
        if not result.success:
            raise DocumentUnreadable("KorDoc could not read the document")
        return render(result, s.output)


def render(result: Any, output: OutputFormat) -> str:
    """The text handed to the graph for one successful ParseResult."""
    if output != "paged":
        return result.markdown or ""
    pages: list[Mapping[str, Any]] = result.pages or []
    if not pages:
        return result.markdown or ""
    parts = []
    for i, page in enumerate(pages, start=1):
        number = page.get("pageNumber")
        n = number if isinstance(number, int) else i
        parts.append(f"{PAGE_MARKER.format(n=n)}\n{page.get('markdown') or ''}")
    return "\n\n".join(parts)


async def _quietly_close(client: _Client) -> None:
    try:
        await client.aclose()
    except Exception:  # closing must not mask the original outcome
        pass
