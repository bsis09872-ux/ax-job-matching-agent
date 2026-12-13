"""domain/salary_band.py — 보상 참고 밴드 (WBS 4.4 · 설계 5판 기준, 2026-12-10).

연차 · 희망 기본급 → 레벨 · 하한 · 상한 · 초과 폭 · 위 레벨 밴드 안인지 (state.SalaryCheck).
보상 참고 MCP 서버 (4.1) 가 이 함수를 도구로 감싼다 (응답 = salary_band(...).model_dump()).
보상 정보는 참고용이다 — 점수 · 순위 · 선별에 쓰지 않는다. 파일 · 네트워크 · LLM 을 다루지 않는다.

밴드의 값 (레벨별 연차 시작 · 하한 · 상한) 은 정책 파일이 준다 (SalaryBandPolicy). 토스의 실제 처우가 아닌
프로젝트 가정 밴드다. 단위는 연 기본급, 만원이다 (성과급 · 스톡옵션 · 초과근무수당 제외).
희망 기본급을 쓸 수 없으면 (없음 · 총보상 · 불분명) 이 함수를 부르지 않는다 → State.salary = None,
salary_status = "not_applicable", "희망 기본급" 질문.
연차는 만 연차로 센다 (소수점 버림).
"""

from pydantic import BaseModel, Field, model_validator

from job_matching.domain.state import LEVELS, Level, SalaryCheck


class Band(BaseModel):
    """레벨 하나의 밴드. 금액은 만원, 연 기본급."""

    min_years: int = Field(ge=0)  # 이 레벨이 시작하는 만 연차
    low: int = Field(gt=0)
    high: int = Field(gt=0)


class SalaryBandPolicy(BaseModel):
    """보상 참고 밴드표 (정책 데이터). 값은 정책 파일이 준다 — 기본값이 없다."""

    version: str
    max_base_pay: int = Field(
        gt=0
    )  # 만원. 이보다 크면 원 단위로 잘못 들어온 값으로 본다
    bands: dict[Level, Band]

    @model_validator(mode="after")
    def _ordered(self):
        if list(self.bands) != LEVELS:
            raise ValueError(f"밴드는 {LEVELS} 를 이 순서로 모두 가져야 한다")
        starts = [b.min_years for b in self.bands.values()]
        if starts[0] != 0 or any(
            a >= b for a, b in zip(starts, starts[1:], strict=False)
        ):
            raise ValueError("연차 시작은 0 에서 출발해 레벨마다 커져야 한다")
        if bad := [lv for lv, b in self.bands.items() if b.low >= b.high]:
            raise ValueError(f"하한이 상한보다 작아야 한다: {bad}")
        return self


def level_of(years: float, policy: SalaryBandPolicy) -> str:
    """연차 → 레벨. 만 연차로 센다 (소수점을 버린다)."""
    if years < 0:
        raise ValueError(f"연차가 음수다: {years}")
    return [lv for lv, b in policy.bands.items() if int(years) >= b.min_years][-1]


def salary_band(years: float, base_pay: int, policy: SalaryBandPolicy) -> SalaryCheck:
    """연차 · 희망 기본급 (만원) → 레벨 밴드와 넘은 폭 (참고).

    상한 이하면 over_pct 0. 상한을 넘으면 넘은 폭 (%) 과 한 레벨 위 밴드의 상한 안인지 (fits_upper).
    가장 높은 레벨은 위 레벨이 없어 fits_upper None.
    """
    if not 0 < base_pay <= policy.max_base_pay:
        raise ValueError(f"희망 기본급은 만원 단위의 양수다: {base_pay}")
    level = level_of(years, policy)
    band = policy.bands[level]
    if base_pay <= band.high:
        return SalaryCheck(level=level, low=band.low, high=band.high, over_pct=0)
    up = LEVELS.index(level) + 1
    fits_upper = base_pay <= policy.bands[LEVELS[up]].high if up < len(LEVELS) else None
    return SalaryCheck(
        level=level,
        low=band.low,
        high=band.high,
        over_pct=(base_pay - band.high) / band.high * 100,
        fits_upper=fits_upper,
    )
