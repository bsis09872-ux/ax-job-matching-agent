"""MCP-first document source: when the Drive API fallback may and may not be used."""

from unittest.mock import AsyncMock, Mock, patch

import pytest

from job_matching.infrastructure.drive.google_drive import (
    PDF_MIME,
    AuthenticationRequired,
    BoundaryError,
    DriveError,
)
from job_matching.infrastructure.drive.google_drive_mcp import (
    AdminPolicyBlocked,
    ApprovalDenied,
    ApprovalRequired,
    ListingIncomplete,
)
from job_matching.infrastructure.drive.source import DriveDocumentSource

BASE = "job_matching.infrastructure.drive.source"


def source(*, fallback, download=None, listing=None):
    mcp = Mock()
    mcp.download_pdf = AsyncMock(side_effect=download, return_value=b"%PDF-mcp")
    mcp.list_files = AsyncMock(
        side_effect=listing,
        return_value=[
            {"id": "b", "mimeType": PDF_MIME},
            {"id": "a", "mimeType": PDF_MIME},
        ],
    )
    return DriveDocumentSource(mcp, Mock(), "folder", api_fallback=fallback), mcp


@pytest.mark.asyncio
async def test_mcp_is_the_default_path():
    docs, mcp = source(fallback=True)
    with patch(f"{BASE}.download_pdf") as api:
        assert await docs.fetch("a") == b"%PDF-mcp"
        assert await docs.list_pdfs() == ["a", "b"]
    api.assert_not_called()
    assert docs.served == {"a": "mcp"} and docs.listed_by == "mcp"
    assert docs.counts() == {"mcp": 1, "api": 0}


@pytest.mark.asyncio
async def test_api_fallback_only_when_mcp_cannot_serve_the_file():
    docs, _ = source(fallback=True, download=ApprovalRequired("fixed"))
    with patch(f"{BASE}.download_pdf", return_value=b"%PDF-api") as api:
        assert await docs.fetch("a") == b"%PDF-api"
    assert api.call_args.args[1:] == ("folder", "a")
    assert docs.counts() == {"mcp": 0, "api": 1}


@pytest.mark.asyncio
async def test_listing_falls_back_when_search_leaves_files_out():
    docs, _ = source(fallback=True, listing=ListingIncomplete("fixed"))
    items = [{"id": "x", "mimeType": PDF_MIME}, {"id": "y", "mimeType": "text/plain"}]
    with patch(f"{BASE}.list_children", return_value=items):
        assert await docs.list_pdfs() == ["x"]
    assert docs.listed_by == "api"


@pytest.mark.asyncio
async def test_without_fallback_the_mcp_error_is_raised():
    docs, _ = source(fallback=False, download=ApprovalRequired("fixed"))
    with patch(f"{BASE}.download_pdf") as api, pytest.raises(ApprovalRequired):
        await docs.fetch("a")
    api.assert_not_called()
    docs, _ = source(fallback=False, listing=ListingIncomplete("fixed"))
    with pytest.raises(ListingIncomplete):
        await docs.list_pdfs()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        ApprovalDenied("fixed"),  # a human said no
        AdminPolicyBlocked("fixed"),  # a policy said no
        BoundaryError("fixed"),
        AuthenticationRequired("fixed"),
        DriveError("fixed"),
    ],
)
async def test_decisions_and_other_failures_are_never_routed_around(error):
    docs, _ = source(fallback=True, download=error)
    with patch(f"{BASE}.download_pdf") as api, pytest.raises(type(error)):
        await docs.fetch("a")
    api.assert_not_called()
    assert docs.served == {}


@pytest.mark.asyncio
async def test_invalid_reference_is_refused_before_any_call():
    docs, mcp = source(fallback=True)
    with pytest.raises(BoundaryError):
        await docs.fetch("root")
    mcp.download_pdf.assert_not_awaited()
