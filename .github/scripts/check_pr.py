import json
import os
import re
import sys
from pathlib import Path


REQUIRED_CHECKS = (
    "변경 파일 및 내용을 직접 확인했습니다.",
    "브랜치 및 폴더 관리 규칙을 준수했습니다.",
    "필요한 테스트 또는 문서 검증을 수행했습니다.",
    "민감정보 및 공개 불가 자료가 포함되지 않았습니다.",
)


def validate_pr(body: str) -> list[str]:
    errors = []

    section = re.search(
        r"^## Self Review\s*\n(.*?)(?=^## |\Z)",
        body,
        flags=re.MULTILINE | re.DOTALL,
    )

    if not section:
        return ["Self Review section is missing."]

    checklist = section.group(1)

    for item in REQUIRED_CHECKS:
        pattern = (
            r"^\s*-\s+\[[xX]\]\s+"
            + re.escape(item)
            + r"[ \t]*$"
        )

        if not re.search(
            pattern,
            checklist,
            flags=re.MULTILINE,
        ):
            errors.append(f"Unchecked or missing: {item}")

    return errors


def main() -> int:
    event_path = os.environ.get("GITHUB_EVENT_PATH")

    if not event_path:
        print("ERROR: GITHUB_EVENT_PATH is missing.")
        return 1

    event = json.loads(
        Path(event_path).read_text(encoding="utf-8")
    )

    pr = event.get("pull_request")

    if not pr:
        print("ERROR: Pull request data is missing.")
        return 1

    errors = []

    if pr["base"]["ref"] != "main":
        errors.append("Pull requests must target main.")

    errors.extend(validate_pr(pr.get("body") or ""))

    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    print("Pull request validation passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())