"""Limited Markdown → Notion block JSON.

API 2025-09-03 has no documented Markdown endpoint (Markdown create/update is
documented from 2026-03-11), so the common Markdown is converted here.
Supported, one construct per line (the seven elements of card design v3 §5):
``# `` / ``## `` / ``### `` headings, ``- `` bullets, ``> `` quotes, pipe tables
(the ``|---|`` row is skipped), blank lines and paragraphs. ``\\|`` is a
literal pipe everywhere. Inline ``**bold**`` is kept; everything
else is plain text — applicant text cannot inject links or other blocks.
"""

import re
from typing import Any

MAX_TEXT = 2000  # Notion rich_text content limit
_SEPARATOR = re.compile(r"^\|(\s*:?-+:?\s*\|)+\s*$")
_PIPE = re.compile(r"(?<!\\)\|")


def rich_text(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    text = text.replace("\\|", "|")
    for i, part in enumerate(text.split("**")):
        bold = i % 2 == 1
        for start in range(0, len(part), MAX_TEXT):
            item: dict[str, Any] = {
                "type": "text",
                "text": {"content": part[start : start + MAX_TEXT]},
            }
            if bold:
                item["annotations"] = {"bold": True}
            out.append(item)
    return out


def block(kind: str, text: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {} if text is None else {"rich_text": rich_text(text)}
    return {"object": "block", "type": kind, kind: body}


def _cells(line: str) -> list[str]:
    inner = line.strip()[1:-1] if line.strip().endswith("|") else line.strip()[1:]
    return [c.strip() for c in _PIPE.split(inner)]


def _table(rows: list[list[str]]) -> dict[str, Any]:
    width = max(len(r) for r in rows)
    return {
        "object": "block",
        "type": "table",
        "table": {
            "table_width": width,
            "has_column_header": True,
            "has_row_header": False,
            "children": [
                {
                    "object": "block",
                    "type": "table_row",
                    "table_row": {
                        "cells": [rich_text(c) for c in r + [""] * (width - len(r))]
                    },
                }
                for r in rows
            ],
        },
    }


def markdown_to_blocks(markdown: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    rows: list[list[str]] = []
    for line in markdown.splitlines():
        if line.startswith("|"):
            if not _SEPARATOR.match(line):
                rows.append(_cells(line))
            continue
        if rows:
            blocks.append(_table(rows))
            rows = []
        if not line.strip():
            continue
        if line.startswith("### "):
            blocks.append(block("heading_3", line[4:]))
        elif line.startswith("## "):
            blocks.append(block("heading_2", line[3:]))
        elif line.startswith("# "):
            blocks.append(block("heading_1", line[2:]))
        elif line.startswith("- "):
            blocks.append(block("bulleted_list_item", line[2:]))
        elif line.startswith("> "):
            blocks.append(block("quote", line[2:]))
        else:
            blocks.append(block("paragraph", line))
    if rows:
        blocks.append(_table(rows))
    return blocks
