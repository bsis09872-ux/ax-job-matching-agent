import json
import os
import sys
from pathlib import Path


def main() -> int:
    event_path = os.environ.get("GITHUB_EVENT_PATH")

    if not event_path:
        print("ERROR: GITHUB_EVENT_PATH is missing.")
        return 1

    event = json.loads(Path(event_path).read_text(encoding="utf-8"))

    pr = event.get("pull_request")

    if not pr:
        print("ERROR: Pull request data is missing.")
        return 1

    errors = []

    if pr["base"]["ref"] != "main":
        errors.append("Pull requests must target main.")

    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    print("Pull request validation passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
