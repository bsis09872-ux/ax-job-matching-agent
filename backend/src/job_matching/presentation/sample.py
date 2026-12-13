"""Read the synthetic BatchReport v1 projection without importing the batch graph."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import quote

from job_matching.domain.selection import select_scope
from job_matching.domain.state import RankEntry

ROOT = Path(__file__).resolve().parents[4]
SAMPLE = Path("backend/tests/fixtures/demo/batch-report.json")


def read_report():
    path = Path(os.environ.get("BATCH_REPORT_PATH", ROOT / SAMPLE))
    if path.is_file() or "BATCH_REPORT_PATH" in os.environ:
        data = path.read_bytes()
    else:
        # The UI branch can precede the merge of the fixture into main.
        data = subprocess.check_output(
            ["git", "show", f"origin/feat/local-batch-wiring:{SAMPLE.as_posix()}"],
            cwd=ROOT,
            timeout=5,
            stderr=subprocess.DEVNULL,
        )
    return json.loads(data.decode("utf-8-sig"))


def project(report):
    if report["report_version"] != "1" or report["synthetic"] is not True:
        raise ValueError("Expected a synthetic BatchReport v1")
    groups = {s["scope"]: s for s in report["selections"]}
    rows = []
    tracks = {}
    for item in report["applicants"]:
        track = item["track"]
        tracks[track] = tracks.get(track, 0) + 1
        rank = item.get("rank")
        score = item.get("score") or {}
        issues = item.get("issues", [])
        flags = []
        if item["status"] == "excluded":
            flags.append("시스템 제외" if issues else "순위 제외")
        if score.get("unknown"):
            flags.append("Unknown")
        if score.get("unresolved"):
            flags.append("검토 필요")
        if not flags:
            flags.append("평가 완료" if rank else "결과 대기")
        markdown = item.get("card_markdown") or ""
        parts = re.split(r"(?m)^## +", markdown)
        sections = [tuple(part.partition("\n")[::2]) for part in parts[1:]]
        rows.append(
            dict(
                **{
                    "rank": None,
                    "score": None,
                    "card_markdown": None,
                    "issues": [],
                    "questions": 0,
                    "risks": 0,
                    "supplement": None,
                    "salary_status": None,
                    "salary_level": None,
                    **item,
                },
                path="/people/" + quote(item["application_id"], safe=""),
                flags=flags,
                position=rank["rank"] if rank else None,
                value=score.get("value"),
                sections=sections,
            )
        )
    # Preserve declared scopes even if a track has no ranked applicants.
    for scope in groups:
        if scope != "전체":
            tracks.setdefault(scope, 0)
    ordered = [s for s in groups if s in tracks] + [
        s for s in tracks if s not in groups
    ]
    tracks = {t: tracks[t] for t in ordered}
    order = {t: i for i, t in enumerate(tracks)}
    rows.sort(
        key=lambda p: (
            order[p["track"]],
            p["position"] is None,
            p["position"] or 0,
            p["application_id"],
        )
    )
    targets = {t: groups[t]["target"] for t in tracks if t in groups}
    limits = {
        t: sum(
            p["track"] == t and p["rank"] is not None and p["rank"]["scope"] == t
            for p in rows
        )
        for t in tracks
    }
    signature = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
    return dict(
        limits=limits,
        report=report,
        tracks=tracks,
        groups=groups,
        targets=targets,
        signature=signature,
        rows=rows,
    )


def preview_selection(data, query, track):
    """Only explicit count changes use the domain selector. Keep report results intact."""
    changes = {}
    for group, limit in data["limits"].items():
        if group not in query or (track and track != group) or not limit:
            continue
        target = int(query[group][0])
        if not 1 <= target <= limit:
            raise ValueError("Invalid selection size")
        if target == data["targets"].get(group):
            continue
        entries = [
            RankEntry.model_validate(p["rank"])
            for p in data["rows"]
            if p["track"] == group and p["rank"] and p["rank"]["scope"] == group
        ]
        changes[group] = dict(target=target, ids=select_scope(entries, target))
    return changes
