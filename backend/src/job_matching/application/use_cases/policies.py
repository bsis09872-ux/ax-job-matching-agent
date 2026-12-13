"""Validate private policy documents against public domain models.

Reading files, parsing YAML and hashing belong to the PolicyProvider. This
module only turns a PolicyDocument into a domain model, and reports a mismatch
by location and error type alone: pydantic's own message echoes input values,
and policy values must not reach logs or error output.
"""

from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from job_matching.application.ports import PolicyProvider
from job_matching.domain.salary_band import SalaryBandPolicy
from job_matching.domain.state import EvaluationPolicy, Posting, SelectionPolicy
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


# Every policy a batch run needs: name -> the domain model that validates it.
POLICY_SHAPES: dict[str, type[BaseModel]] = {
    "fde-posting": Posting,
    "fde-evaluation-policy": EvaluationPolicy,
    "fde-selection-policy": SelectionPolicy,
    "salary-band": SalaryBandPolicy,
}


@dataclass(frozen=True)
class PolicyBundle:
    """All policies of one batch, validated together before the graph starts.

    ``versions`` maps policy name -> content hash. A batch records it when it
    starts and refuses to resume under different policies: one batch, one policy
    version.
    """

    posting: Posting
    evaluation: EvaluationPolicy
    selection: SelectionPolicy
    salary_band: SalaryBandPolicy
    versions: dict[str, str]


def load_policies(provider: PolicyProvider) -> PolicyBundle:
    """Read and validate every policy, failing on the first problem.

    There are no defaults: a missing or malformed policy stops the run here,
    before any applicant is processed.
    """
    loaded = {
        name: load_policy(provider, name, model)
        for name, model in POLICY_SHAPES.items()
    }
    return PolicyBundle(
        posting=loaded["fde-posting"].value,
        evaluation=loaded["fde-evaluation-policy"].value,
        selection=loaded["fde-selection-policy"].value,
        salary_band=loaded["salary-band"].value,
        versions={name: policy.version for name, policy in loaded.items()},
    )
