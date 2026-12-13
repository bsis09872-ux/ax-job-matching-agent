"""Applicant documents from one Drive folder: MCP first, Drive API only as a stated fallback.

Satisfies ``application.contracts.DocumentSource`` (``fetch(ref) -> bytes``).

- The default path is Drive MCP (``DriveMCP``).
- With ``api_fallback=True`` the Drive API (same OAuth token, ``drive.readonly``,
  same folder boundary and checksum checks) is used only when MCP cannot serve
  the file at all: ``ApprovalRequired`` (-32021, no approval prompt offered) or
  ``ListingIncomplete`` (search left files out). That is the shared-folder case
  for teammates signed in with their own account.
- A declined approval (``ApprovalDenied``) or an admin block
  (``AdminPolicyBlocked``) is a human or policy decision and is never routed
  around. Boundary, authentication and other errors are not either.

``served`` records which path returned each reference, so a run can report how
many documents came through MCP and how many through the fallback.
"""

import asyncio
from typing import Any, Literal

from job_matching.infrastructure.drive.google_drive import (
    PDF_MIME,
    download_pdf,
    identifier,
    list_children,
)
from job_matching.infrastructure.drive.google_drive_mcp import (
    ApprovalRequired,
    DriveMCP,
    ListingIncomplete,
)

Path = Literal["mcp", "api"]
FALLBACK_ERRORS = (ApprovalRequired, ListingIncomplete)


class DriveDocumentSource:
    def __init__(
        self, mcp: DriveMCP, drive_service: Any, folder_id: str, *, api_fallback: bool
    ) -> None:
        self._mcp = mcp
        self._service = drive_service
        self._folder = identifier(folder_id)
        self._api_fallback = api_fallback
        self.served: dict[str, Path] = {}
        self.listed_by: Path | None = None

    async def list_pdfs(self) -> list[str]:
        """PDF references in the folder, in a stable order."""
        try:
            items = await self._mcp.list_files()
            self.listed_by = "mcp"
        except FALLBACK_ERRORS:
            if not self._api_fallback:
                raise
            items = await asyncio.to_thread(list_children, self._service, self._folder)
            self.listed_by = "api"
        return sorted(item["id"] for item in items if item.get("mimeType") == PDF_MIME)

    async def fetch(self, ref: str) -> bytes:
        identifier(ref)
        try:
            data = await self._mcp.download_pdf(ref)
            self.served[ref] = "mcp"
        except FALLBACK_ERRORS:
            if not self._api_fallback:
                raise
            data = await asyncio.to_thread(
                download_pdf, self._service, self._folder, ref
            )
            self.served[ref] = "api"
        return data

    def counts(self) -> dict[Path, int]:
        return {
            "mcp": sum(p == "mcp" for p in self.served.values()),
            "api": sum(p == "api" for p in self.served.values()),
        }
