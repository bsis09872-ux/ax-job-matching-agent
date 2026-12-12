import os
import subprocess
import sys
from pathlib import PurePosixPath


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

    return [path for path in result.stdout.decode("utf-8").split("\0") if path]


SUBMODULE_PATH = "internal"
GITLINK_MODE = "160000"


def tree_mode(commit: str, path: str) -> str | None:
    result = subprocess.run(
        ["git", "ls-tree", "-z", commit, "--", path],
        capture_output=True,
        check=True,
    )
    entry = result.stdout.decode("utf-8").rstrip("\0")

    return entry.split(" ", 1)[0] if entry else None


def is_submodule_violation(path: str, head_sha: str) -> bool:
    """The private submodule may only appear as a gitlink, never as files."""
    parts = PurePosixPath(path).parts

    if parts[0] != SUBMODULE_PATH:
        return False

    if len(parts) > 1:
        return True

    mode = tree_mode(head_sha, path)

    return mode is not None and mode != GITLINK_MODE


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


def main() -> int:
    base = os.environ.get("BASE_BRANCH", "")
    base_sha = os.environ.get("BASE_SHA", "")
    head_sha = os.environ.get("HEAD_SHA", "")

    errors = []

    if base != "main":
        errors.append("Pull requests must target main.")

    if not base_sha or not head_sha:
        errors.append("Missing Git commit references.")

    if errors:
        for error in errors:
            print(f"ERROR: {error}")

        return 1

    changed_files = get_changed_files(base_sha, head_sha)

    for path in changed_files:
        if is_private_file(path):
            errors.append(f"Private file detected: {path!r}")
        elif is_submodule_violation(path, head_sha):
            errors.append(f"Private submodule content detected: {path!r}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}")

        return 1

    print(f"Target: {base}")
    print(f"Changed files: {len(changed_files)}")
    print("Repository policy passed.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
