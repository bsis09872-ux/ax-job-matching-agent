import hashlib
from pathlib import Path

import pytest

from job_matching.infrastructure.private.policy_loader import FilePolicyProvider
from job_matching.shared.errors import PolicyError, PrivateResourceUnavailable

FIXTURES = Path(__file__).parents[3] / "fixtures" / "policy"


def test_loads_fixture_with_content_version():
    document = FilePolicyProvider(FIXTURES).load("sample-policy")
    raw = (FIXTURES / "sample-policy.yaml").read_bytes()
    assert document.name == "sample-policy"
    assert document.data["example_weights"] == {"X1": 50, "X2": 50}
    assert document.version == hashlib.sha256(raw).hexdigest()


def test_unset_directory_is_a_clear_error():
    with pytest.raises(PrivateResourceUnavailable, match="submodule"):
        FilePolicyProvider(None)


@pytest.mark.parametrize("make", [lambda p: p / "missing", lambda p: p])
def test_missing_or_empty_directory_is_a_clear_error(tmp_path, make):
    # An uninitialised submodule checks out as an empty directory.
    with pytest.raises(PrivateResourceUnavailable, match="submodule"):
        FilePolicyProvider(make(tmp_path))


@pytest.mark.parametrize("name", ["../secrets", "Sample", "a/b", "", "x.yaml"])
def test_rejects_unsafe_names(name):
    with pytest.raises(PolicyError):
        FilePolicyProvider(FIXTURES).load(name)


def test_missing_policy_does_not_fall_back():
    with pytest.raises(PolicyError, match="not found"):
        FilePolicyProvider(FIXTURES).load("absent")


@pytest.mark.parametrize("content", ["- a\n- b\n", "key: [unclosed\n"])
def test_rejects_non_mapping_or_invalid_yaml(tmp_path, content):
    (tmp_path / "bad.yaml").write_text(content, encoding="utf-8")
    with pytest.raises(PolicyError):
        FilePolicyProvider(tmp_path).load("bad")
