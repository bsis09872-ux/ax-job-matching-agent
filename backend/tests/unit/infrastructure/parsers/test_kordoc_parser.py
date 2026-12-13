"""KorDoc parser adapter with a fake SDK client: no Node, no engine, no real documents."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from kordoc import (
    KordocClosed,
    KordocIncompatibleEngine,
    KordocProtocolError,
    KordocStartError,
    KordocTimeout,
    KordocWorkerCrashed,
)

from job_matching.infrastructure.parsers.kordoc_parser import (
    DocumentUnreadable,
    KordocParser,
    KordocSettings,
    ParserFailed,
    ParserTimeout,
    ParserUnavailable,
    render,
    worker_config,
)

PDF = b"%PDF-1.7\n synthetic bytes"
SECRET = "provider said: 홍길동 010-0000-0000 C:/private/file.pdf"


def ok(markdown="# 경력\n- 합성 문장", pages=None):
    return SimpleNamespace(success=True, markdown=markdown, pages=pages)


class FakeClient:
    def __init__(self, config, *, result=None, error=None, start_error=None):
        self.config = config
        self.result = result if result is not None else ok()
        self.error = error
        self.start_error = start_error
        self.calls = []
        self.started = self.closed = False
        self.seen_files = []

    async def start(self):
        if self.start_error:
            raise self.start_error
        self.started = True
        return self

    async def parse(self, file, *, timeout, **options):
        path = Path(file)
        self.seen_files.append(path)
        self.calls.append({"timeout": timeout, **options})
        assert path.read_bytes().startswith(b"%PDF-")
        assert path.name == "input.pdf"
        if self.error:
            raise self.error
        return self.result

    async def aclose(self):
        self.closed = True


@pytest.fixture
def runtime(tmp_path):
    node = tmp_path / "node.exe"
    cli = tmp_path / "cli.js"
    node.write_bytes(b"")
    cli.write_text("")
    return node, cli


def settings(runtime, **kw):
    node, cli = runtime
    base = {"node": node, "cli": cli, "output": "markdown", "timeout_seconds": 5.0}
    return KordocSettings(**(base | kw))


def make(runtime, clients=None, **kw):
    clients = [] if clients is None else clients
    client_kw = {k: kw.pop(k) for k in ("result", "error", "start_error") if k in kw}

    def factory(config):
        clients.append(FakeClient(config, **client_kw))
        return clients[-1]

    return KordocParser(settings(runtime, **kw), client_factory=factory), clients


@pytest.mark.asyncio
async def test_parses_markdown_with_ocr_off_and_bounded_timeout(runtime):
    clients = []
    parser, _ = make(runtime, clients)
    async with parser:
        text = await parser.parse(PDF, kind="이력서")
    assert text == "# 경력\n- 합성 문장"
    (client,) = clients
    assert client.calls == [
        {"timeout": 5.0, "ocr": False, "plain": False, "images": False}
    ]
    assert client.started and client.closed


@pytest.mark.asyncio
async def test_plain_and_ocr_options_reach_the_engine(runtime):
    clients = []
    parser, _ = make(runtime, clients, output="plain", ocr="force")
    async with parser:
        await parser.parse(PDF, kind="포트폴리오")
    assert clients[0].calls[0]["plain"] is True
    assert clients[0].calls[0]["ocr"] == "force"


@pytest.mark.asyncio
async def test_kind_does_not_change_the_request(runtime):
    clients = []
    parser, _ = make(runtime, clients)
    async with parser:
        await parser.parse(PDF, kind="이력서")
        await parser.parse(PDF, kind="포트폴리오")
    assert clients[0].calls[0] == clients[0].calls[1]


def test_paged_output_marks_each_page():
    result = ok(
        markdown="a\n\nb",
        pages=[{"pageNumber": 1, "markdown": "a"}, {"pageNumber": 2, "markdown": "b"}],
    )
    assert render(result, "paged") == "<!-- page 1 -->\na\n\n<!-- page 2 -->\nb"
    assert render(result, "markdown") == "a\n\nb"


def test_paged_output_without_pages_falls_back_to_markdown():
    assert render(ok(markdown="a", pages=None), "paged") == "a"
    assert render(ok(markdown=None), "markdown") == ""


def test_paged_output_numbers_pages_without_a_page_number():
    result = ok(pages=[{"markdown": "a"}, {"pageNumber": "x", "markdown": None}])
    assert render(result, "paged") == "<!-- page 1 -->\na\n\n<!-- page 2 -->\n"


@pytest.mark.asyncio
async def test_temporary_files_are_removed_after_success_and_close(runtime):
    clients = []
    parser, _ = make(runtime, clients)
    async with parser:
        await parser.parse(PDF, kind="이력서")
        root = Path(clients[0].config.temp_dir)
        assert root.is_dir() and list(root.iterdir()) == []
        assert not clients[0].seen_files[0].exists()
    assert not root.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (KordocTimeout(SECRET), ParserTimeout),
        (KordocWorkerCrashed(SECRET, SECRET), ParserFailed),
        (KordocProtocolError("X", SECRET), ParserFailed),
        (KordocClosed(SECRET), ParserFailed),
        (KordocStartError(SECRET), ParserUnavailable),
    ],
)
async def test_sdk_errors_become_fixed_messages_and_leave_no_files(
    runtime, error, expected
):
    clients = []
    parser, _ = make(runtime, clients, error=error)
    async with parser:
        with pytest.raises(expected) as info:
            await parser.parse(PDF, kind="이력서")
        root = Path(clients[0].config.temp_dir)
        assert list(root.iterdir()) == []
    assert SECRET not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__
    assert not root.exists()


@pytest.mark.asyncio
async def test_unreadable_document_is_an_error_not_empty_text(runtime):
    failed = SimpleNamespace(success=False, markdown="", pages=None, error=SECRET)
    parser, _ = make(runtime, result=failed)
    async with parser:
        with pytest.raises(DocumentUnreadable) as info:
            await parser.parse(PDF, kind="이력서")
    assert SECRET not in str(info.value)


@pytest.mark.asyncio
async def test_readable_document_without_text_returns_empty(runtime):
    parser, _ = make(runtime, result=ok(markdown=""))
    async with parser:
        assert await parser.parse(PDF, kind="이력서") == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data", [b"", b"not a pdf at all", b"%PDF-" + b"x" * 64, "text", bytearray(b"x")]
)
async def test_bad_input_is_rejected_before_the_engine(runtime, data):
    clients = []
    parser, _ = make(runtime, clients, max_bytes=32)
    async with parser:
        with pytest.raises(DocumentUnreadable):
            await parser.parse(data, kind="이력서")
    assert clients[0].calls == []


@pytest.mark.asyncio
async def test_memoryview_input_is_accepted(runtime):
    parser, _ = make(runtime)
    async with parser:
        assert await parser.parse(memoryview(PDF), kind="이력서")


@pytest.mark.asyncio
async def test_missing_runtime_fails_with_a_fixed_message(tmp_path):
    clients = []
    s = KordocSettings(
        node=tmp_path / "missing-node",
        cli=tmp_path / "missing-cli.js",
        output="markdown",
        timeout_seconds=1.0,
    )
    parser = KordocParser(s, client_factory=lambda c: clients.append(c))
    with pytest.raises(ParserUnavailable) as info:
        await parser.parse(PDF, kind="이력서")
    assert str(info.value) == "KorDoc runtime is not available"
    assert clients == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (KordocStartError(SECRET), ParserUnavailable),
        (KordocIncompatibleEngine(SECRET), ParserUnavailable),
        (FileNotFoundError(SECRET), ParserUnavailable),
        (KordocClosed(SECRET), ParserFailed),
    ],
)
async def test_worker_start_failure_cleans_up(runtime, error, expected):
    clients = []
    parser, _ = make(runtime, clients, start_error=error)
    with pytest.raises(expected) as info:
        await parser.start()
    assert SECRET not in str(info.value)
    assert clients[0].closed
    assert not Path(clients[0].config.temp_dir).exists()


@pytest.mark.asyncio
async def test_parse_starts_lazily_once_and_closed_parser_refuses(runtime):
    clients = []
    parser, _ = make(runtime, clients)
    await parser.parse(PDF, kind="이력서")
    await parser.parse(PDF, kind="이력서")
    assert len(clients) == 1
    await parser.aclose()
    await parser.aclose()  # idempotent
    with pytest.raises(ParserFailed):
        await parser.parse(PDF, kind="이력서")


def test_worker_config_pins_paths_and_hides_credentials(runtime, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    monkeypatch.setenv("KORDOC_CLI", "elsewhere")
    s = settings(runtime, max_workers=2)
    config = worker_config(s, "tmp-root")
    assert config.node == str(runtime[0]) and config.cli == str(runtime[1])
    assert config.request_timeout == 5.0 and config.max_workers == 2
    assert config.temp_dir == "tmp-root"
    env = config.environment()
    assert env["KORDOC_OFFLINE"] == "1"
    assert "OPENAI_API_KEY" not in env and "KORDOC_CLI" not in env
    if os.environ.get("PATH"):
        assert env["PATH"] == os.environ["PATH"]


@pytest.mark.parametrize(
    "bad",
    [
        {"output": "html"},
        {"ocr": "on"},
        {"timeout_seconds": 0},
        {"start_timeout_seconds": -1},
        {"max_workers": 0},
        {"max_bytes": 0},
    ],
)
def test_settings_reject_invalid_values(runtime, bad):
    with pytest.raises(ValueError):
        settings(runtime, **bad)


def test_output_format_has_no_default(runtime):
    node, cli = runtime
    with pytest.raises(TypeError):
        KordocSettings(node=node, cli=cli, timeout_seconds=1.0)  # type: ignore[call-arg]
