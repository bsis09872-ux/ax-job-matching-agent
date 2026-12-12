"""보상 참고 밴드 테스트 (WBS 4.4) — 레벨 배정 · 넘은 폭 · 밴드표 검사.

밴드의 금액은 테스트용 가짜 값이다 — 프로젝트의 가정 밴드가 아니다 (실제 값은 비공개 정책 파일에만 있다).
"""

import pytest
from pydantic import ValidationError

from job_matching.domain.salary_band import SalaryBandPolicy, level_of, salary_band

BANDS = {
    "L1": dict(min_years=0, low=1000, high=2000),
    "L2": dict(min_years=2, low=2000, high=3000),
    "L3": dict(min_years=5, low=3000, high=4000),
    "L4": dict(min_years=9, low=4000, high=5000),
    "L5": dict(min_years=14, low=5000, high=6000),
}
POLICY = SalaryBandPolicy(version="b1", max_base_pay=50_000, bands=BANDS)


def test_level_uses_whole_years():
    """레벨은 만 연차로 정한다 — 소수점은 버린다 (4.9년은 4년)."""
    years = (0, 1.9, 2, 4.9, 5, 8.5, 9, 13.9, 14, 30)
    assert [level_of(y, POLICY) for y in years] == [
        "L1",
        "L1",
        "L2",
        "L2",
        "L3",
        "L3",
        "L4",
        "L4",
        "L5",
        "L5",
    ]
    with pytest.raises(ValueError, match="음수"):
        level_of(-1, POLICY)


def test_inside_and_over_the_band():
    """상한 이하면 넘은 폭 0. 넘으면 넘은 폭 (%) 과 한 레벨 위 밴드 안인지를 돌려준다."""
    inside = salary_band(5, 4000, POLICY)  # 상한과 같으면 밴드 안이다
    assert (inside.level, inside.low, inside.high) == ("L3", 3000, 4000)
    assert (inside.over_pct, inside.fits_upper) == (0, None)

    over = salary_band(5, 4400, POLICY)  # (4400 − 4000) ÷ 4000 = 10%
    assert over.over_pct == pytest.approx(10.0) and over.fits_upper is True
    assert (
        salary_band(5, 5200, POLICY).fits_upper is False
    )  # 위 레벨 상한 5000 도 넘는다
    assert salary_band(20, 6600, POLICY).fits_upper is None  # 맨 위 레벨은 위가 없다


@pytest.mark.parametrize("pay", [0, -100, 50_001, 90_000_000])
def test_wrong_unit_is_rejected(pay):
    """만원 단위의 양수만 받는다. 원 단위로 잘못 들어온 값은 계산하지 않는다."""
    with pytest.raises(ValueError, match="만원 단위"):
        salary_band(5, pay, POLICY)


@pytest.mark.parametrize(
    "bands",
    [
        {lv: b for lv, b in BANDS.items() if lv != "L5"},
        {**BANDS, "L3": dict(min_years=5, low=4000, high=3000)},
        {**BANDS, "L3": dict(min_years=1, low=3000, high=4000)},
        dict(reversed(BANDS.items())),
    ],
    ids=["레벨 빠짐", "하한이 상한보다 큼", "연차가 거꾸로", "레벨 순서가 거꾸로"],
)
def test_bad_band_table_is_rejected(bands):
    """잘못 옮겨 적은 밴드표는 만들어지지 않는다."""
    with pytest.raises(ValidationError):
        SalaryBandPolicy(version="b1", max_base_pay=50_000, bands=bands)
