"""Validate private policy documents against public domain models.

Reading files, parsing YAML and hashing belong to the PolicyProvider. This
module only turns a PolicyDocument into a domain model, and reports a mismatch
by location and error type alone: pydantic's own message echoes input values,
and policy values must not reach logs or error output.
"""

from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from job_matching.application.ports import PolicyProvider
from job_matching.shared.errors import PolicyError


@dataclass(frozen=True)
class ValidatedPolicy[M: BaseModel]:
    name: str
    value: M
    version: str  # content hash from the provider, kept for reproducibility


def load_policy[M: BaseModel](
    provider: PolicyProvider, name: str, model: type[M]
) -> ValidatedPolicy[M]:
    document = provider.load(name)
    try:
        value = model.model_validate(document.data)
    except ValidationError as exc:
        where = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or '<root>'}: {error['type']}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        # `from None` drops the original error, whose text contains the values.
        raise PolicyError(
            f"Policy {name!r} does not match {model.__name__} ({where})"
        ) from None
    return ValidatedPolicy(name=name, value=value, version=document.version)
