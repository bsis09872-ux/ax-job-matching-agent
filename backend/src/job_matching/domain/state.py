"""domain/state.py — 약속 코드 (WBS 1.7 개정 · 설계 5판, 2026-12-10).

영민 · 배서인이 함께 import 하는 경계다. 데이터 모양과 그 모양이 지켜야 할 검사, 그리고 두 사람이 같은 답을 내야 하는
작은 규칙 (평가자 출력 검증 · 이견 경로 · 선별 목표 인원) 만 둔다. 점수 계산은 3.4 (eval_weights.py), 이견 판별 · 집계는
3.6 (consensus.py), 순위 · 선별은 8.1 · 8.2 가 하고, 노드 연결은 그래프가 한다. 파일 · 네트워크 · LLM 을 다루지 않는다.

여기에는 모양만 있고 값은 없다. 가중치 · 소유권 · 횟수 · 비율 · 글자 수 기준 같은 정책 값은 정책 파일이 준다
(PolicyProvider 로 읽어 model_validate 로 검증). 정책 모델의 칸에는 기본값을 두지 않는다 — 파일에 없으면 오류다.

통합 설계서 (toss-match-architecture-v1, 12-10) 기준
- 합불 판정 없음: 지원자별 평가 결과 (EvaluationResult) 를 저장하고, 배치가 끝나면 순위 · 선별 (BatchState).
- 역할 분리형 선택적 합의: 기준 소유권 (EvaluationPolicy.owners),
  비소유자는 Challenge 만, 이견 유형별 경로 (ROUTES), 미해결 기준은 등급을 비우고 "검토 필요" (임의 점수 확정 금지).
- 평가 출력 계약 (설계서 06) = CriterionResult: criterion_id · owner · grade · status · evidence_ids · rationale ·
  challenges · round · rubric_version.
- 신입 · 경력 트랙별 가중치 (EvaluationPolicy.weights). 같은 기준 · 같은 등급 척도.
- Unknown 은 지원자 쪽 원인만. 시스템 원인은 Ledger · output_issues() 에서 막고, 남으면 SystemIssue —
  Unknown · 0점으로 바꾸지 않고 순위에서 뺀다 (EvaluationResult.rankable).
- 포트폴리오 보충은 Unknown 이 있을 때만, 정책이 정한 횟수만 (SupplementRecord). 합의 조정과 카운터를 나눈다.
- 선별 정책 (SelectionPolicy): ratio · count · hiring_multiplier, 모드별 필수값 검증, 경계 동점 포함.
- 보상 정보 (SalaryCheck) 는 참고용 — 점수 · 순위 · 선별에 쓰지 않는다. 판정용 갈래 (route) 는 뺐다.
  조회 결과는 salary_status 로 남긴다. 조회 실패는 SystemIssue 가 아니다 — 순위에서 빼지 않는다.
- 평가 제한: 사실 종류에 나이 · 학력 · 가족관계 칸이 없다. 평가는 개인정보를 가린 서류로만 한다.
"""

import math
import operator
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, Field, computed_field, model_validator

# ── 값의 종류 ──────────────────────────────────────────
Grade = Literal[
    1, 2, 3, 4
]  # 1 키워드 나열 · 2 수행 · 3 수치 있는 성과 · 4 반복된 성과. Unknown = None
CriterionId = Literal["C1", "C2", "C3", "C4", "C5"]
SalaryStatus = Literal["pending", "success", "not_applicable", "failed"]
CRITERIA: dict[str, str] = {
    "C1": "직무 적합",
    "C2": "임팩트 근거",
    "C3": "실행 · 개선 사이클",
    "C4": "설계 · 검증 판단",
    "C5": "현장 안착 · 협업",
}
Evaluator = Literal["Tech Lead", "HR Agent"]
Track = Literal["신입", "경력"]  # 분류 기준은 미결 — 접수 때 들어온다
Scope = Literal["신입", "경력", "전체"]  # 순위 범위 (SelectionPolicy.ranking_scope)
DocKind = Literal["이력서", "포트폴리오"]
FactKind = Literal[
    "경력", "프로젝트", "성과", "기술", "희망 연봉"
]  # 나이 · 학력 · 가족관계는 담을 칸이 없다
Role = Literal["FDE"]  # 통합 설계서는 FDE 만 다룬다. Brain 공고를 둘지는 미결
CriterionStatus = Literal["확정", "unknown", "검토 필요"]
DisagreementKind = Literal[
    "사실 충돌", "해석 충돌", "정보 부족", "정책 충돌", "시스템 오류"
]
Stage = Literal["파싱", "근거 장부", "평가 출력", "정책", "발행"]
QuestionSource = Literal[
    "unknown", "검토 필요", "추론된 위험", "희망 기본급", "문화 가치"
]
Level = Literal["L1", "L2", "L3", "L4", "L5"]
LEVELS: list[str] = ["L1", "L2", "L3", "L4", "L5"]

# 이견 유형 → 경로 (설계서 02). 평가 축이 달라서 생긴 점수 차이는 이견이 아니다
ROUTES: dict[str, str] = {
    "사실 충돌": "원문 재검증",
    "해석 충돌": "쟁점 정리",
    "정보 부족": "Unknown 유지 · 보충",
    "정책 충돌": "사람 확인 · 동일 배치 재적용",
    "시스템 오류": "재처리",
}


def _norm(s: str) -> str:
    """줄바꿈 · 공백 차이는 같은 글자로 본다 (PDF 추출이 줄을 끊는다)."""
    return " ".join(s.split())


# ── ① 접수 · 정책 데이터 ────────────────────────────────
class Application(BaseModel):
    """접수 한 건. 이름은 카드에만 쓰고 LLM 에는 넘기지 않는다."""

    id: str
    name: str
    track: Track
    resume_ref: str  # 이력서 원본 위치 (Drive 파일 ID)
    portfolio_ref: str | None = None  # 포트폴리오 (선택 서류). 있으면 제출한 것

    @computed_field
    @property
    def portfolio_submitted(self) -> bool:
        return self.portfolio_ref is not None


class Requirement(BaseModel):
    """공고 원문 한 줄. 판정에 쓰지 않고 C1 직무 적합을 평가하는 맥락이 된다 (사전 탈락 게이트 없음)."""

    id: str
    kind: Literal["하는 일", "자격요건", "우대사항"]
    text: str
    quote: str  # 공고 원문 구절


class Posting(BaseModel):
    id: str
    role: Role
    version: str
    requirements: list[Requirement]
    required_docs: list[DocKind] = [
        "이력서"
    ]  # 필수 서류만 먼저 파싱한다 (정확한 범위는 공고 설정, 미결 9)
    optional_docs: list[DocKind] = ["포트폴리오"]  # Unknown 이 있을 때만 연다


class EvaluationPolicy(BaseModel):
    """평가 정책. 같은 배치에는 같은 정책 버전을 쓴다 (설계서 06). 값은 정책 파일이 준다 — 기본값이 없다."""

    version: str
    rubric_version: str
    weights: dict[
        Track, dict[CriterionId, int]
    ]  # 가중치가 없는 트랙은 평가하지 않는다 (SystemIssue "정책")
    owners: dict[CriterionId, Evaluator]  # 기준마다 등급을 매기는 평가자
    max_rounds: int = Field(ge=1)  # 평가 회차의 한도 (재평가 포함)
    max_supplements: int = Field(ge=0)  # 포트폴리오 보충 횟수의 한도
    min_text_chars: int = Field(
        ge=1
    )  # 이력서 글자가 이보다 적으면 글자 추출 실패로 본다

    @model_validator(mode="after")
    def _complete(self):
        for track, w in self.weights.items():
            if set(w) != set(CRITERIA) or sum(w.values()) != 100:
                raise ValueError(
                    f"{track} 가중치는 C1~C5 를 모두 갖고 합이 100 이어야 한다"
                )
        if set(self.owners) != set(CRITERIA):
            raise ValueError("기준마다 소유자가 하나씩 있어야 한다")
        return self

    def owned_by(self, evaluator: str) -> set[str]:
        return {c for c, o in self.owners.items() if o == evaluator}


# ── ② 입력 · 근거 수집 — 근거 장부 ──────────────────────
class Document(BaseModel):
    """파싱한 서류. 평가에는 개인정보를 가린 글자만 쓴다."""

    kind: DocKind
    text: str
    masked: bool = False


class Fact(BaseModel):
    """근거 장부 한 줄. 사실마다 원문 구절이 붙는다."""

    id: str  # "F1", "F2" … 한 번 붙은 번호는 바꾸지 않는다
    source: DocKind = "이력서"
    kind: FactKind
    claim: str  # 사실 한 줄. 해석은 쓰지 않는다
    quote: str = Field(min_length=1)  # 원문 구절, 글자 그대로
    links: list[
        CriterionId
    ] = []  # 이 사실이 말하는 기준 — 사실 연결 누락을 잡는 데 쓴다


class Ledger(BaseModel):
    """근거 장부. 만들어지는 순간 시스템 원인을 막는다 — Unknown 으로 넘기지 않는다."""

    documents: list[Document]
    facts: list[Fact] = []
    min_text_chars: int = Field(ge=1)  # EvaluationPolicy.min_text_chars

    @model_validator(mode="after")
    def _guard(self):
        docs = {d.kind: d for d in self.documents}
        if len(docs) != len(self.documents):
            raise ValueError("같은 종류의 서류가 두 번 들어왔다")
        if "이력서" not in docs:
            raise ValueError("이력서가 없다")
        if unmasked := [k for k, d in docs.items() if not d.masked]:
            raise ValueError(f"개인정보 마스킹 전: {unmasked}")
        # ponytail: 글자 추출 실패를 글자 수로만 본다. 깨진 글자는 비율 검사를 더한다
        if (n := len(_norm(docs["이력서"].text))) < self.min_text_chars:
            raise ValueError(f"글자 추출 실패: 이력서 글자가 {n}자")
        if bad := [
            f.id
            for f in self.facts
            if f.source not in docs or _norm(f.quote) not in _norm(docs[f.source].text)
        ]:
            raise ValueError(f"인용 불일치: {bad} 의 구절이 원문에 없다")
        ids = [f.id for f in self.facts]
        if len(ids) != len(set(ids)):
            raise ValueError("사실 ID 가 겹친다")
        return self


def add_facts(ledger: Ledger, doc: Document, facts: list[Fact]) -> Ledger:
    """포트폴리오 보충: 서류와 사실을 더한다. 있던 사실은 그대로 두고 새 번호만 붙인다 —
    평가자가 이미 인용한 근거 ID 가 다른 사실을 가리키지 않게. 같은 서류를 두 번 더하면 장부가 받지 않는다."""
    if clash := {f.id for f in facts} & {f.id for f in ledger.facts}:
        raise ValueError(f"이미 있는 사실 ID: {sorted(clash)}")
    return Ledger(
        documents=[*ledger.documents, doc],
        facts=[*ledger.facts, *facts],
        min_text_chars=ledger.min_text_chars,
    )


# ── ③ 독립 평가 — 평가자 출력 (LLM 구조화 출력) ─────────
class CriterionEval(BaseModel):
    """소유 기준 하나에 매긴 등급."""

    criterion_id: CriterionId
    grade: Grade | None = None  # None = Unknown: 지원자가 하지 않았거나 쓰지 않았다
    evidence_ids: list[str] = []  # Unknown 인데 적혀 있으면 "보았지만 근거가 아니다"
    rationale: str = ""

    @model_validator(mode="after")
    def _needs_evidence(self):
        if self.grade is not None and not self.evidence_ids:
            raise ValueError(f"{self.criterion_id}: 등급에는 근거 ID 가 있어야 한다")
        return self


class Challenge(BaseModel):
    """비소유 기준에 내는 이의. 근거 없는 이의는 받지 않는다 — 투표가 아니다."""

    criterion_id: CriterionId
    about: Literal[
        "사실", "해석"
    ]  # 이견 판별 (3.6) 이 사실 충돌 · 해석 충돌을 가르는 단서
    claim: str
    evidence_ids: list[str] = Field(min_length=1)
    proposed_grade: Grade | None = None


class Risk(BaseModel):
    """추론된 위험. 점수에 넣지 않고 면접 질문으로만 간다."""

    kind: Literal["잦은 이직", "경력 단절", "과잉 스펙"]
    evidence_ids: list[str] = Field(min_length=1)
    question: str


class EvaluatorOutput(BaseModel):
    """평가자 한 사람의 출력 (3.3). 같은 근거 장부를 받고, 상대의 점수는 보지 않는다."""

    evaluator: Evaluator
    round: int = Field(default=1, ge=1)
    evals: list[CriterionEval]  # 소유 기준만
    challenges: list[Challenge] = []  # 비소유 기준에만
    risks: list[Risk] = []  # HR Agent 만

    @model_validator(mode="after")
    def _shape(self):
        own = [e.criterion_id for e in self.evals]
        if len(own) != len(set(own)):
            raise ValueError(f"{self.evaluator}: 같은 기준을 두 번 매겼다")
        if self.risks and self.evaluator != "HR Agent":
            raise ValueError("추론된 위험은 HR Agent 만 적는다")
        return self


def output_issues(
    out: EvaluatorOutput, ledger: Ledger, policy: EvaluationPolicy
) -> list[str]:
    """출력 검증 (Output Validator): 소유권 · 근거 ID · 사실 연결 누락. 빈 목록이 아니면 그 평가자를 다시 부르고,
    다시 해도 남으면 SystemIssue(stage="평가 출력") — Unknown 으로 바꾸지 않는다."""
    mine, have = policy.owned_by(out.evaluator), {e.criterion_id for e in out.evals}
    issues = []
    if missing := mine - have:
        issues.append(f"소유 기준 {sorted(missing)} 을 매기지 않았다")
    if foreign := have - mine:
        issues.append(
            f"소유하지 않은 기준 {sorted(foreign)} 에 등급을 매겼다 — 이의 (Challenge) 로만 낸다"
        )
    if own_ch := {c.criterion_id for c in out.challenges} & mine:
        issues.append(f"자기 기준 {sorted(own_ch)} 에 이의를 냈다")
    ids = {f.id for f in ledger.facts}
    cited = (
        [(e.criterion_id, e.evidence_ids) for e in out.evals]
        + [(c.criterion_id, c.evidence_ids) for c in out.challenges]
        + [(r.kind, r.evidence_ids) for r in out.risks]
    )
    for target, fids in cited:
        if loose := set(fids) - ids:
            issues.append(f"{target}: 장부에 없는 근거 {sorted(loose)}")
    for e in out.evals:
        if e.grade is None:
            linked = {f.id for f in ledger.facts if e.criterion_id in f.links}
            if unseen := linked - set(e.evidence_ids):
                issues.append(
                    f"{e.criterion_id}: 연결된 근거 {sorted(unseen)} 을 보지 않고 Unknown"
                )
            elif linked and not e.rationale:
                issues.append(
                    f"{e.criterion_id}: 연결된 근거를 쓰지 않은 이유 (rationale) 가 없다"
                )
    return issues


# ── ④ 합의 — 이견 · 기준별 결과 (3.6 이 만든다) ─────────
class Disagreement(BaseModel):
    """이견 판별 기록. 회차를 붙여 쌓는다."""

    round: int = Field(ge=1)
    criterion_id: CriterionId
    kind: DisagreementKind
    owner_grade: Grade | None = None
    challenger_grade: Grade | None = None
    evidence_ids: list[str] = []

    @computed_field
    @property
    def route(self) -> str:
        return ROUTES[self.kind]


class CriterionResult(BaseModel):
    """평가 출력 계약 (설계서 06) — 기준마다 하나. 점수 · 순위 · 카드가 이 값을 읽는다."""

    criterion_id: CriterionId
    owner: Evaluator
    grade: Grade | None = None
    status: CriterionStatus
    evidence_ids: list[str] = []
    rationale: str = ""
    challenges: list[Challenge] = []  # 이 기준에 들어온 이의 — 카드에 함께 싣는다
    round: int = Field(default=1, ge=1)  # 마지막 회차
    rubric_version: str

    @model_validator(mode="after")
    def _consistent(self):
        if self.status == "확정" and (self.grade is None or not self.evidence_ids):
            raise ValueError(f"{self.criterion_id}: 확정에는 등급과 근거가 있어야 한다")
        if self.status != "확정" and self.grade is not None:
            raise ValueError(
                f"{self.criterion_id}: {self.status} 는 등급을 비운다 (임의 점수 확정 금지)"
            )
        return self


# ── ⑤ 보충 · 점수 · 시스템 원인 ─────────────────────────
class SupplementRecord(BaseModel):
    """포트폴리오 보충 기록 (내부 로그). 제출 여부 자체는 가감점하지 않는다."""

    submitted: bool
    ran: int = Field(
        default=0, ge=0
    )  # 보충을 실행한 횟수 — EvaluationPolicy.max_supplements 까지
    failed: bool = False  # 수집 · 파싱 실패 — 기존 평가를 그대로 둔다
    unknown_before: list[CriterionId] = []
    unknown_after: list[CriterionId] = []
    added_fact_ids: list[str] = []

    @model_validator(mode="after")
    def _consistent(self):
        if self.ran and not self.submitted:
            raise ValueError("제출하지 않은 포트폴리오로 보충할 수 없다")
        if not set(self.unknown_after) <= set(self.unknown_before):
            raise ValueError("보충한 뒤에 Unknown 이 늘 수 없다")
        if self.failed and self.added_fact_ids:
            raise ValueError("실패한 보충은 근거를 더하지 않는다")
        return self


class Score(BaseModel):
    """점수 (3.4, 설계서 06). 기준 점수 s = (등급 − 1) ÷ 3 × 100, W = 가중치 합, C = 확인된 기준의 가중치 합."""

    value: float | None  # 대표 점수 R = Σ(확인) w·s ÷ C. C = 0 이면 None
    low: float  # 최저 가능 점수 = Σ(확인) w·s ÷ W
    high: float  # 최고 가능 점수 = 최저 + (W − C) ÷ W × 100
    coverage: float  # C ÷ W × 100
    unknown: list[CriterionId] = []  # 근거 없음 (지원자 쪽)
    unresolved: list[
        CriterionId
    ] = []  # 검토 필요 — 범위에 넣는 방식은 미결 7, 지금은 Unknown 과 같이 경계에만

    @model_validator(mode="after")
    def _range(self):
        if (self.value is None) != (self.coverage == 0):
            raise ValueError("대표 점수는 확인된 기준이 하나도 없을 때만 비운다")
        if self.value is not None and not self.low <= self.value <= self.high:
            raise ValueError("대표 점수가 가능 범위 밖이다")
        if (self.low == self.high) != (not (self.unknown or self.unresolved)):
            raise ValueError("범위는 Unknown · 검토 필요 기준이 있을 때만 벌어진다")
        return self


class SystemIssue(BaseModel):
    """다시 시도해도 남은 시스템 원인. Unknown · 0점으로 바꾸지 않고, 복구 전에는 순위 확정에서 뺀다."""

    stage: Stage
    detail: str
    retries: int = Field(default=0, ge=0)


# ── 보상 참고 (4.4 함수 · 4.1 MCP) ──────────────────────
class PayAsk(BaseModel):
    """희망 연봉. 기본급으로 적힌 금액만 참고 밴드에 견준다."""

    amount: int | None = None  # 만원
    basis: Literal["기본급", "총보상", "불분명", "없음"] = "없음"
    fact_id: str | None = None

    @property
    def usable(self) -> bool:
        """False 면 "희망 기본급" 질문. 총보상은 환산하지 않는다."""
        return self.basis == "기본급" and self.amount is not None


class SalaryCheck(BaseModel):
    """salary_band() 의 출력 = 보상 참고 MCP 응답. 가정 밴드이며 점수 · 순위 · 선별에 쓰지 않는다."""

    level: Level
    low: int  # 만원, 연 기본급
    high: int
    over_pct: float  # 상한을 넘은 폭 %, 밴드 안이면 0
    fits_upper: bool | None = (
        None  # 한 레벨 위 밴드 안인지 (참고). 넘지 않았거나 위 레벨이 없으면 (L5) None
    )


# ── ⑥ 저장된 평가 결과 — 지원자 그래프의 끝 · 배치의 입력 ─
class EvaluationResult(BaseModel):
    """선별 설정을 바꾸면 이 값으로 다시 선별한다 — LLM 평가 · 합의 · 보충을 반복하지 않는다."""

    application_id: str
    track: Track
    criteria: dict[CriterionId, CriterionResult] = {}
    score: Score | None = None
    facts: list[Fact] = []
    risks: list[Risk] = []
    supplement: SupplementRecord
    salary: SalaryCheck | None = None  # salary_status 가 success 일 때만 값이 있다
    salary_status: SalaryStatus = "pending"
    issues: list[SystemIssue] = []
    policy_version: str
    rubric_version: str
    model_name: str
    prompt_versions: dict[str, int] = {}

    @computed_field
    @property
    def rankable(self) -> bool:
        """순위에 들어가는가. 시스템 원인이 남았거나 대표 점수가 없으면 사람 검토로 간다."""
        return (
            not self.issues and self.score is not None and self.score.value is not None
        )

    @model_validator(mode="after")
    def _traceable(self):
        if (self.salary_status == "success") != (self.salary is not None):
            raise ValueError("보상 참고 값은 salary_status 가 success 일 때만 있다")
        if not self.issues:
            if set(self.criteria) != set(CRITERIA) or self.score is None:
                raise ValueError(
                    "시스템 원인이 없으면 기준 다섯 개의 결과와 점수가 모두 있어야 한다"
                )

            def by(s):
                return {c for c, r in self.criteria.items() if r.status == s}

            if set(self.score.unknown) != by("unknown") or set(
                self.score.unresolved
            ) != by("검토 필요"):
                raise ValueError("점수의 unknown · unresolved 가 기준별 결과와 다르다")
        ids = {f.id for f in self.facts}
        cited = (
            {i for r in self.criteria.values() for i in r.evidence_ids}
            | {
                i
                for r in self.criteria.values()
                for c in r.challenges
                for i in c.evidence_ids
            }
            | {i for r in self.risks for i in r.evidence_ids}
        )
        if loose := cited - ids:
            raise ValueError(f"근거 장부에 없는 근거 ID: {sorted(loose)}")
        return self


# ── ⑦ 배치 — 순위 · 선별 (8.1 · 8.2 · 8.3) ───────────────
class RankEntry(BaseModel):
    """배치 순위 한 줄. 같은 대표 점수는 같은 순위 (1, 2, 2, 4)."""

    application_id: str
    scope: Scope
    rank: int = Field(ge=1)
    value: float
    low: float
    high: float


class SelectionPolicy(BaseModel):
    """선별 정책 (설계서 03). 모드별 필수값만 쓰고, 상충하거나 잘못된 설정은 받지 않는다.
    값은 정책 파일이 준다 — 모드 · 비율 · 순위 범위 · 올림 방식에 기본값이 없다."""

    version: str
    mode: Literal["ratio", "count", "hiring_multiplier"]
    ratio: float | None = None  # ratio 모드: 0 초과 1 이하
    top_k: int | None = None  # count 모드: 양의 정수
    hiring_target: int | None = None  # hiring_multiplier 모드: 채용 예정 인원
    multiplier: float | None = None  # hiring_multiplier 모드: 유한한 양수
    ranking_scope: Literal["per_track", "all"]  # 트랙마다 따로 줄 세울지
    rounding: Literal["ceil", "floor"]  # 소수 인원을 올릴지 내릴지
    include_boundary_ties: Literal[True] = True  # 고정 — 경계 동점자 전원 포함
    boundary_overlap: Literal["pending"] = (
        "pending"  # 가능 점수 범위가 겹칠 때 — 미확정
    )

    @model_validator(mode="after")
    def _mode_fields(self):
        need = {
            "ratio": ["ratio"],
            "count": ["top_k"],
            "hiring_multiplier": ["hiring_target", "multiplier"],
        }[self.mode]
        if extra := [
            f
            for f in ("ratio", "top_k", "hiring_target", "multiplier")
            if f not in need and getattr(self, f) is not None
        ]:
            raise ValueError(f"{self.mode} 모드에 쓰지 않는 값이 있다: {extra}")
        if missing := [f for f in need if getattr(self, f) is None]:
            raise ValueError(f"{self.mode} 모드에 필요한 값이 없다: {missing}")
        if self.mode == "ratio" and not 0 < self.ratio <= 1:
            raise ValueError("ratio 는 0 초과 1 이하")
        if self.mode == "count" and self.top_k < 1:
            raise ValueError("top_k 는 양의 정수")
        if self.mode == "hiring_multiplier" and (
            self.hiring_target < 1
            or not (math.isfinite(self.multiplier) and self.multiplier > 0)
        ):
            raise ValueError("hiring_target 은 양의 정수, multiplier 는 유한한 양수")
        return self

    def target(self, n: int) -> int:
        """목표 인원. n = 그 순위 범위의 평가 가능한 지원자 수. 경계 동점자는 이 수를 넘겨서라도 모두 넣는다 (8.2)."""
        if n <= 0:
            return 0
        rnd = math.ceil if self.rounding == "ceil" else math.floor
        if self.mode == "count":
            k = self.top_k
        else:  # round(…, 9): 100 × 0.07 = 7.000000000000001 이 올림으로 8 이 되지 않게
            k = rnd(
                round(
                    n * self.ratio
                    if self.mode == "ratio"
                    else self.hiring_target * self.multiplier,
                    9,
                )
            )
        return min(n, k)


class SelectionResult(BaseModel):
    """선별 결과와 감사 기록 — 순위 범위마다 하나. 같은 평가 결과로 다시 선별해도 이 기록이 남는다."""

    batch_id: str
    scope: Scope
    policy: SelectionPolicy  # 적용 모드 · 설정값 · 정책 버전
    results_version: str  # 어느 평가 결과로 선별했나
    n: int = Field(ge=0)  # 평가 가능한 지원자 수
    target: int = Field(ge=0)
    selected: list[str]
    tie_added: int = Field(default=0, ge=0)  # 경계 동점으로 더 넣은 인원
    excluded: list[
        str
    ] = []  # 순위에서 뺀 지원자 (시스템 원인 · 대표 점수 없음) → 사람 검토
    requested_by: str | None = None  # 누가 적용했나 (정책 변경 권한은 미결 6)

    @model_validator(mode="after")
    def _counts(self):
        if self.target != self.policy.target(self.n):
            raise ValueError("목표 인원이 선별 정책의 계산과 다르다")
        if (
            len(set(self.selected)) != len(self.selected)
            or len(self.selected) != self.target + self.tie_added
        ):
            raise ValueError("선별 인원 = 목표 인원 + 동점 추가 인원 (겹침 없이)")
        return self


# ── ⑧ 질문 · 카드 (선별 지원자만) ───────────────────────
class Question(BaseModel):
    """예상 면접 질문 (3.10)."""

    interview: Literal["직무", "문화"]
    source: QuestionSource
    criterion_id: CriterionId | None = None
    text: str
    evidence_ids: list[str] = []


class Card(BaseModel):
    """평가 카드 (5.4 템플릿 · 4.3 Notion 발행). 합불 판정은 없고, 결정과 사유는 인사팀이 카드 속성에 적는다."""

    application: Application  # 이름 · 원본 위치 · 포트폴리오 제출 여부
    result: EvaluationResult  # 기준별 결과 · 근거 · 이의 · 점수 범위 · 보상 참고
    rank: RankEntry
    questions: list[Question] = []
    batch_id: str
    selection_version: str

    @model_validator(mode="after")
    def _traceable(self):
        if (
            not self.application.id
            == self.result.application_id
            == self.rank.application_id
        ):
            raise ValueError("카드의 지원자가 서로 다르다")
        if not self.result.rankable:
            raise ValueError("순위에 들지 않은 결과로 카드를 만들 수 없다")
        if loose := {i for q in self.questions for i in q.evidence_ids} - {
            f.id for f in self.result.facts
        }:
            raise ValueError(f"질문이 장부에 없는 근거를 가리킨다: {sorted(loose)}")
        return self


# ── 그래프 State ────────────────────────────────────────
class ApplicantState(TypedDict, total=False):
    """지원자 한 명의 평가 서브그래프. 끝에서 result 를 배치로 넘긴다."""

    # 접수
    application: Application
    posting: Posting
    policy: EvaluationPolicy
    model_name: str
    prompt_versions: Annotated[
        dict[str, int], operator.or_
    ]  # Langfuse 프롬프트 이름 → 버전 (6.1). LLM 노드마다 더한다
    # 입력 · 근거 수집 (4.5 파서 · 3.2)
    ledger: Ledger
    years_of_exp: (
        float | None
    )  # 보상 참고 레벨에만 쓴다 (신입 · 경력 분류에 쓸지는 미결)
    desired_pay: PayAsk
    salary: SalaryCheck | None  # 보상 참고 (4.1). 조회에 성공했을 때만 값이 있다
    salary_status: SalaryStatus  # 실패는 여기에만 남긴다 (system_issues 에 넣지 않는다)
    # 독립 평가 (3.3) — 국소 재평가는 그 평가자의 출력을 갈아 끼운다
    tech_lead: EvaluatorOutput
    hr_agent: EvaluatorOutput
    # 합의 (3.6 함수 · 3.5 연결 · 3.7 · 3.9)
    disagreements: Annotated[list[Disagreement], operator.add]  # 회차별로 쌓는다
    consensus_round: int  # 조정 카운터 — EvaluationPolicy.max_rounds 까지
    criteria: dict[CriterionId, CriterionResult]
    # 포트폴리오 보충 (3.8) — 보충 카운터는 supplement.ran, 조정 카운터와 따로
    supplement: SupplementRecord
    # 점수 (3.4)
    score: Score | None
    # 시스템 원인
    system_issues: Annotated[list[SystemIssue], operator.add]
    # 끝
    result: EvaluationResult


class BatchState(TypedDict, total=False):
    """공고 하나의 지원서 묶음 — Supervisor 그래프. 지원자 서브그래프를 나눠 돌리고 (Send), 끝나면 순위 · 선별."""

    batch_id: str
    posting: Posting
    policy: EvaluationPolicy
    selection_policy: SelectionPolicy
    applications: list[Application]
    results: Annotated[
        list[EvaluationResult], operator.add
    ]  # 지원자 서브그래프마다 하나
    results_version: str
    ranking: list[RankEntry]
    selections: list[SelectionResult]  # 순위 범위마다 (per_track 이면 트랙마다)
    questions: Annotated[
        dict[str, list[Question]], operator.or_
    ]  # 지원자 ID → 질문 (선별 지원자만)
    cards: Annotated[
        dict[str, str], operator.or_
    ]  # 지원자 ID → Notion 카드 주소. 있으면 새로 만들지 않는다 (내용 갱신은 발행 단계가 정한다)
    system_issues: Annotated[
        list[SystemIssue], operator.add
    ]  # 발행 실패 등 — 발행 단계만 재시도


# 체크포인트 (5.2) 가 되살려도 되는 타입. 없으면 LangGraph 가 경고하고, 엄격 모드에서는 막는다
#   AsyncPostgresSaver(conn, serde=JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES))
CHECKPOINT_TYPES = [
    (__name__, m.__name__)
    for m in (
        Application,
        Requirement,
        Posting,
        EvaluationPolicy,
        Document,
        Fact,
        Ledger,
        CriterionEval,
        Challenge,
        Risk,
        EvaluatorOutput,
        Disagreement,
        CriterionResult,
        SupplementRecord,
        Score,
        SystemIssue,
        PayAsk,
        SalaryCheck,
        EvaluationResult,
        RankEntry,
        SelectionPolicy,
        SelectionResult,
        Question,
        Card,
    )
]
