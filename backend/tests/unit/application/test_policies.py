from pathlib import Path

import pytest

from job_matching.application.use_cases.policies import (
    POLICY_SHAPES,
    load_policies,
    load_policy,
)
from job_matching.domain.salary_band import SalaryBandPolicy
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider
from job_matching.shared.errors import PolicyError

FIXTURES = Path(__file__).parents[2] / "fixtures" / "policy"


def test_load_policy_validates_and_keeps_the_content_hash():
    provider = FilePolicyProvider(FIXTURES)
    loaded = load_policy(provider, "salary-band", SalaryBandPolicy)
    assert isinstance(loaded.value, SalaryBandPolicy)
    assert loaded.name == "salary-band"
    assert loaded.version == provider.load("salary-band").version


def test_mismatch_reports_location_and_type_but_never_values(tmp_path):
    marker = "value-that-must-not-leak"
    (tmp_path / "salary-band.yaml").write_text(
        f"version: {marker}\nmax_base_pay: not-a-number-{marker}\nbands: {{}}\n",
        encoding="utf-8",
    )
    with pytest.raises(PolicyError) as caught:
        load_policy(FilePolicyProvider(tmp_path), "salary-band", SalaryBandPolicy)
    message = str(caught.value)
    assert "max_base_pay" in message and "int_parsing" in message
    assert marker not in message
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_provider_errors_pass_through_unchanged():
    with pytest.raises(PolicyError, match="was not found"):
        load_policy(FilePolicyProvider(FIXTURES), "absent", SalaryBandPolicy)


def test_load_policies_validates_every_policy_and_records_versions():
    provider = FilePolicyProvider(FIXTURES)
    bundle = load_policies(provider)
    assert set(bundle.versions) == set(POLICY_SHAPES)
    assert bundle.versions["fde-posting"] == provider.load("fde-posting").version
    assert bundle.selection.version and bundle.evaluation.version


def test_load_policies_fails_fast_on_a_missing_policy(tmp_path):
    for name in ("fde-posting", "fde-evaluation-policy", "fde-selection-policy"):
        (tmp_path / f"{name}.yaml").write_bytes(
            (FIXTURES / f"{name}.yaml").read_bytes()
        )
    with pytest.raises(PolicyError, match="salary-band"):
        load_policies(FilePolicyProvider(tmp_path))
