"""Load private policy documents (YAML) from a directory.

In operation the directory lives inside the internal/ private submodule. Public
CI points the loader at clearly fake fixtures instead. The loader never falls
back to built-in values: a missing policy is an error.
"""

import hashlib
import re
from pathlib import Path

import yaml

from job_matching.application.ports import PolicyDocument
from job_matching.shared.errors import PolicyError, PrivateResourceUnavailable

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

SUBMODULE_HINT = (
    "Initialise the private submodule with `git submodule update --init internal` "
    "and set JOB_MATCHING_POLICY_DIR to its policy directory."
)


class FilePolicyProvider:
    def __init__(self, root: Path | None) -> None:
        if root is None:
            raise PrivateResourceUnavailable(
                f"JOB_MATCHING_POLICY_DIR is not set. {SUBMODULE_HINT}"
            )
        resolved = root.resolve()
        if not resolved.is_dir() or not any(resolved.iterdir()):
            raise PrivateResourceUnavailable(
                f"Policy directory is missing or empty. {SUBMODULE_HINT}"
            )
        self._root = resolved

    def load(self, name: str) -> PolicyDocument:
        if not _NAME.fullmatch(name):
            raise PolicyError(f"Invalid policy name {name!r}")
        path = (self._root / f"{name}.yaml").resolve()
        if not path.is_relative_to(self._root):
            raise PolicyError(f"Policy {name!r} is outside the policy directory")
        try:
            raw = path.read_bytes()
        except FileNotFoundError as exc:
            raise PolicyError(f"Policy {name!r} was not found") from exc
        try:
            data = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise PolicyError(f"Policy {name!r} is not valid YAML") from exc
        if not isinstance(data, dict):
            raise PolicyError(f"Policy {name!r} must be a mapping")
        version = hashlib.sha256(raw).hexdigest()
        return PolicyDocument(name=name, data=data, version=version)
