"""Rule-based masking: synthetic text only."""

import asyncio

import pytest

from job_matching.infrastructure.privacy.rule_masker import RuleBasedMasker, mask_text

NAME = "가나다"


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("가나다 이력서", "[이름] 이력서"),
        ("가 나 다 (FDE 지원)", "[이름] (FDE 지원)"),
        ("연락처 010-0000-0000", "연락처 [연락처]"),
        ("휴대폰 +82 10 0000 0000", "휴대폰 [연락처]"),
        ("사무실 02)000-0000 / 031-000-0000", "사무실 [연락처] / [연락처]"),
        ("메일 someone.x+cv@example.co.kr", "메일 [이메일]"),
        ("주민번호 000101-3000000", "주민번호 [주민번호]"),
        ("성별: 여 | 나이 30", "성별: [가림] | 나이 [가림]"),
        ("| 주소 | 어느시 어느구 1 |", "| 주소 | [가림] |"),
        ("생년월일 2000.01.01", "생년월일 [가림]"),
        ("주소 어느시 어느구 1길", "주소 [가림]"),
        ("종교: 없음", "종교: [가림]"),
        ("이름: 가나다", "이름: [이름]"),
    ],
)
def test_personal_information_is_replaced_with_tokens(raw, masked):
    assert mask_text(raw, NAME) == masked


@pytest.mark.parametrize(
    "evidence",
    [
        "2019.03 ~ 2023.02 예시 주식회사 백엔드 개발 (Python, 월 120만 사용자)",
        "2023-01-15 출시, 처리 시간 30% 단축, 매출 1,234,567,890원",
        "GitHub: https://github.com/example-org/project",
        "가족 중심의 문화를 좋아합니다",
        "주소 체계 개편 프로젝트를 이끌었다",
    ],
)
def test_evidence_and_prose_stay(evidence):
    assert mask_text(evidence, NAME) == evidence


def test_short_names_do_not_mask_ordinary_words():
    assert mask_text("김 팀장과 협업", "김") == "김 팀장과 협업"


def test_masker_satisfies_the_contract():
    out = asyncio.run(
        RuleBasedMasker().mask(
            "가나다 010-0000-0000", kind="이력서", applicant_name=NAME
        )
    )
    assert out == "[이름] [연락처]"
