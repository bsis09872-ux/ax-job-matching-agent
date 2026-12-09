import os
import re
import subprocess
import sys
from pathlib import PurePosixPath


BRANCH_PATTERN = re.compile(
    r"^(lab|agent|chore)/[a-z0-9]+(?:-[a-z0-9]+)*$"
)

ALLOWED_ROOT_FILES = {
    "README.md",
    "CONTRIBUTING.md",
    "LICENSE",
    ".gitignore",
    ".gitattributes",
    ".env.example",
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "ruff.toml",
}


def get_changed_files(
    base_sha: str,
    head_sha: str,
) -> list[str]:
    result = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            "--no-renames",
            "-z",
            f"{base_sha}...{head_sha}",
        ],
        capture_output=True,
        check=True,
    )

    return [
        path
        for path in result.stdout.decode("utf-8").split("\0")
        if path
    ]


def is_private_file(path: str) -> bool:
    parts = PurePosixPath(path).parts
    filename = parts[-1]

    if "private-docs" in parts or "secrets" in parts:
        return True

    if filename == ".env":
        return True

    if filename.startswith(".env.") and filename != ".env.example":
        return True

    return filename.endswith((".pem", ".key"))


def is_allowed_path(scope: str, path: str) -> bool:
    if is_private_file(path):
        return False

    if scope == "lab":
        return path.startswith("lab/")

    if scope == "agent":
        return path.startswith("agent/")

    if scope == "chore":
        return (
            path.startswith((".github/", "guides/"))
            or path in ALLOWED_ROOT_FILES
        )

    return False


def main() -> int:
    branch = os.environ.get("HEAD_BRANCH", "")
    base = os.environ.get("BASE_BRANCH", "")
    base_sha = os.environ.get("BASE_SHA", "")
    head_sha = os.environ.get("HEAD_SHA", "")

    errors = []

    if base != "main":
        errors.append("Pull requests must target main.")

    match = BRANCH_PATTERN.fullmatch(branch)

    if not match:
        errors.append(f"Invalid branch name: {branch}")

    if not base_sha or not head_sha:
        errors.append("Missing Git commit references.")

    if errors:
        for error in errors:
            print(f"ERROR: {error}")

        return 1

    scope = match.group(1)
    changed_files = get_changed_files(base_sha, head_sha)

    for path in changed_files:
        if not is_allowed_path(scope, path):
            errors.append(f"Disallowed path: {path!r}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}")

        return 1

    print(f"Branch: {branch}")
    print(f"Target: {base}")
    print(f"Changed files: {len(changed_files)}")
    print("Repository policy passed.")

    return 0


if __name__ == "__main__":
    sys.exit(main())