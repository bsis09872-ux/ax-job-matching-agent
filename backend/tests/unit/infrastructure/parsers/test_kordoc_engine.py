"""Opt-in check against a real local KorDoc engine with a PDF built in the test.

Runs only when JOB_MATCHING_TEST_KORDOC_NODE (node executable) and
JOB_MATCHING_TEST_KORDOC_CLI (node_modules/kordoc/dist/cli.js) are set. The
worker is a local subprocess over pipes; no network and no real documents.
"""

import os
import tempfile
from pathlib import Path

import pytest

from job_matching.domain.state import _norm
from job_matching.infrastructure.parsers.kordoc_parser import (
    DocumentUnreadable,
    KordocParser,
    KordocSettings,
)

NODE = os.environ.get("JOB_MATCHING_TEST_KORDOC_NODE")
CLI = os.environ.get("JOB_MATCHING_TEST_KORDOC_CLI")
pytestmark = pytest.mark.skipif(
    not (NODE and CLI),
    reason="set JOB_MATCHING_TEST_KORDOC_NODE and JOB_MATCHING_TEST_KORDOC_CLI to run",
)

LINES = ["Synthetic resume for parser tests", "Built a batch pipeline in Python"]


def synthetic_pdf(pages: list[list[str]]) -> bytes:
    """A minimal PDF with Helvetica text, one content stream per page."""
    objects: list[bytes] = []
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, lines in enumerate(pages):
        ops = ["BT", "/F1 12 Tf", "72 720 Td", "14 TL"]
        ops += [f"({line}) Tj T*" for line in lines]
        stream = "\n".join([*ops, "ET"]).encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode()
        )
        objects.append(
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def make(output) -> KordocParser:
    return KordocParser(
        KordocSettings(
            node=Path(NODE), cli=Path(CLI), output=output, timeout_seconds=60.0
        )
    )


def leftovers() -> list[str]:
    tmp = Path(tempfile.gettempdir())
    return sorted(p.name for p in tmp.glob("job-matching-kordoc-*"))


@pytest.mark.asyncio
async def test_real_engine_reads_text_and_leaves_no_temp_files():
    before = leftovers()
    data = synthetic_pdf([LINES, ["Second page line"]])
    async with make("markdown") as parser:
        text = await parser.parse(data, kind="이력서")
        with pytest.raises(DocumentUnreadable):
            await parser.parse(b"%PDF-1.7 garbage", kind="이력서")
    for line in LINES:
        assert _norm(line) in _norm(text)
    async with make("paged") as parser:
        paged = await parser.parse(data, kind="이력서")
    assert "<!-- page 1 -->" in paged and "<!-- page 2 -->" in paged
    assert leftovers() == before


def test_engine_runs_on_checkpoint_event_loop():
    """The production Windows loop must support both psycopg and the Node worker."""
    from job_matching.shared import aio

    async def parse():
        async with make("markdown") as parser:
            return await parser.parse(synthetic_pdf([LINES]), kind="이력서")

    text = aio.run(parse())
    assert all(_norm(line) in _norm(text) for line in LINES)
