"""정책 파일 계약 테스트 — 정책 파일 (YAML) → 정책 로더 → domain 모델 검증.

정책의 모양은 domain 모델이 정하고, 값은 비공개 정책 파일에만 있다. 여기서는 가짜 값이 든 견본 파일
(backend/tests/fixtures/policy/) 로 "이 이름의 파일이 이 모델로 읽힌다" 는 약속만 고정한다.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from job_matching.domain.salary_band import SalaryBandPolicy
from job_matching.domain.state import EvaluationPolicy, Posting, SelectionPolicy
from job_matching.infrastructure.private.policy_loader import FilePolicyProvider

FIXTURES = Path(__file__).parents[1] / "fixtures" / "policy"

# 정책 파일 이름 → 그 파일을 검증하는 모델
SHAPES = {
    "fde-posting": Posting,
    "fde-evaluation-policy": EvaluationPolicy,
    "fde-selection-policy": SelectionPolicy,
    "salary-band": SalaryBandPolicy,
}


@pytest.mark.parametrize(("name", "model"), SHAPES.items())
def test_policy_file_validates(name, model):
    """견본 정책 파일이 로더를 거쳐 모델 검증을 통과한다."""
    document = FilePolicyProvider(FIXTURES).load(name)
    policy = model.model_validate(document.data)
    assert policy.version == "fixture-0"  # 파일 안의 버전 — 사람이 올린다
    assert len(document.version) == 64  # 내용의 sha256 — 한 글자만 바뀌어도 달라진다


def test_bad_policy_values_are_rejected():
    """잘못된 정책 값은 읽는 순간 거절된다 — 기본값으로 대체하지 않는다."""
    provider = FilePolicyProvider(FIXTURES)

    evaluation = dict(provider.load("fde-evaluation-policy").data)
    lopsided = {"C1": 50, "C2": 50, "C3": 20, "C4": 20, "C5": 10}  # 합이 150 이다
    with pytest.raises(ValidationError):
        EvaluationPolicy.model_validate({**evaluation, "weights": {"경력": lopsided}})
    del evaluation["max_rounds"]
    with pytest.raises(ValidationError):
        EvaluationPolicy.model_validate(evaluation)

    selection = dict(provider.load("fde-selection-policy").data)
    with pytest.raises(ValidationError):  # 비율 모드에 지정 인원이 섞였다
        SelectionPolicy.model_validate({**selection, "top_k": 30})
