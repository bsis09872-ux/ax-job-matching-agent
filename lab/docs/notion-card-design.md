# Notion 평가 카드 설계

- 판: v3 · 2026-12-13 팀 합의로 확정
- 확인 기준: 공개 main `f3b7b5b` (PR #21 병합 뒤)
- 구현 반영: 공개 main `b70a1f0` (PR #22 병합 뒤) 의 발행 코드에 맞춰 §1 · §2 · §5 · §6 · §7 · §10 의 구현 상태를 고쳤다. 규칙이 달라진 곳은 §6 의 재선별 행 하나다. 그 밖의 확정 내용은 그대로다
- 상태: **확정**. Notion 쓰기 구현과 DB 변경은 이 문서를 따른다. 뒤로 미룬 것은 §8 에 모았다
- 담당: 설계 · 로직 담당 — Domain · 평가 정책 · 계산 · 카드 템플릿과 렌더러 / 그래프 · 연동 담당 — LangGraph · MCP · Notion 발행 · 웹
- 구조와 계층 규칙은 [Architecture Guide](../../guides/architecture-guide.md) 가 기준이다
- 이 문서의 카드 예시는 합성 데이터다. 실제 지원자도, 실제 정책 값으로 계산한 숫자도 아니다

## 0. v2 초안에서 바뀐 것

v2 는 저장소에 올리지 않은 초안이다. 그 초안을 약속 코드 (`domain/state.py`), 스키마 문서, 통합 설계, 이미 있는 카드 템플릿과 대조했다. 원칙이 어긋난 곳은 없었고, 아래 아홉 가지를 정리했다.

| # | 항목 | v2 | v3 | 까닭 |
|---|---|---|---|---|
| 1 | 렌더러 | `application/cards/renderer.py` 를 새로 만든다 | **이미 있는 `application/card.py` · `card.md.j2` 를 쓴다** | 카드 템플릿 (WBS 5.4) 은 12-11 에 만들어 테스트까지 있다. 두 번 만들지 않는다 |
| 2 | 보상 참고 | 금액 · 초과율 미노출 (제안) | **확정: 참고 레벨과 상태만** | 가정 밴드의 금액이 실제 처우처럼 읽히지 않게 한다. 기존 템플릿은 금액을 실었으므로 템플릿을 고쳤다 |
| 3 | 포트폴리오 보충 | 보충 여부 · 결과 표시 | **제출 여부와 보충 상태만** (실행함 · 실행 안 함 · 실패) | 보충 전후의 Unknown 과 더해진 근거는 내부 기록이다. 제출을 가감점하지 않는다는 원칙을 카드에서 지킨다 |
| 4 | 지원자 요약 | Fact 기반, 고르는 규칙 없음 | **고정 규칙**: 확정된 기준을 등급이 높은 순으로, 그 기준의 첫 근거. 많아야 세 줄 | 사실을 임의로 고르면 그 선택이 판단이 된다 |
| 5 | `selection_version` | 재선별마다 바뀌고 순서를 가리는 값 | **선별 정책 판** (선별 정책 파일의 `version`) 그대로 | 스키마 문서의 뜻이다. 갱신 여부는 본문 해시로, 선별 여부는 선별 결과로 가린다 (§6) |
| 6 | `BatchState.cards` | "URL 이 있어도 생략하지 않음" 을 협의 | **주석을 고쳤다** (PR #20): "있으면 새로 만들지 않는다 (내용 갱신은 발행 단계가 정한다)" | 원래 뜻은 중복 생성 방지다. 타입과 호출 모양은 그대로다 |
| 7 | DB 속성 | 16개 | **15개** | 카드 키 · 선별 버전을 빼고 이력서 원본을 더했다. "근거 커버리지" 는 "기준 확인율" 로 |
| 8 | PostgreSQL 발행 기록 | 제안 | **MVP 밖** | `BatchState.cards` 가 이미 체크포인트에 남는다. 중복은 발행 전 조회로 막는다 |
| 9 | 보상 참고 조회 상태 | 없음 (`salary` 가 None 이면 한 가지 문구) | **`EvaluationResult.salary_status`** 에 따라 다르게 적는다 | MCP 장애로 조회하지 못한 것과 견줄 값이 없는 것을 가른다 (12-13 협의) |

## 1. 현재 구현 및 확정 원칙

Salary MCP, Notion MCP 구현 완료. Streamable HTTP 통일. 자체 Python MCP 서버가 Notion REST API (`2025-09-03`) 를 부른다. 기본 도구는 `check_connection` · `describe_target` · `check_card_schema` 셋이고 읽기 전용이다. 카드 발행 도구 다섯 (`find_card` · `list_batch_cards` · `create_card` · `update_card` · `set_card_selection`) 은 구현됐지만 카드 스키마를 승인하기 전이라 서버에 등록하지 않는다 (`card_writes` 를 켤 때만 등록하고, wiring 은 아직 켜지 않는다). DEV / PROD 토큰과 접근 격리는 검증됐고, 쓰기 권한은 아직 검증하지 않았다. PostgreSQL 은 체크포인트용으로 구성됐다.

원칙:

- 서비스는 합격 · 불합격을 정하지 않는다. 최종 판단은 인사팀이다. 카드에 판정 문구를 싣지 않는다.
- 기존 `Card` 모델을 그대로 쓴다. Domain 파일은 설계 · 로직 담당만 고친다.
- 카드 본문은 Application 의 렌더러 하나가 만든다. Notion 발행과 웹 화면이 같은 Markdown 을 쓴다.
- 인사팀이 직접 적은 값 (결정 · 사유) 은 어떤 자동 갱신에서도 건드리지 않는다.
- 추론된 위험은 필터 속성으로 쓰지 않는다. 면접 질문으로만 싣는다.
- 가정 밴드의 금액과 넘은 폭은 카드에 싣지 않는다.
- 지원자 이름은 카드에만 쓴다. 발행 도구는 그래프의 코드가 직접 부르고, LLM 에이전트의 도구로 내놓지 않는다. 발행 단계의 입력 (이름 · 본문) 을 실행 추적에 싣지 않는다.

## 2. 최신 코드 검토

| 파일 | 확인 결과 |
|---|---|
| `domain/state.py` | `Card(application, result, rank, questions, batch_id, selection_version)`. 순위에 든 결과만 받는다 |
| `domain/ranking.py` | 대표 점수 순, 트랙별 또는 전체, 같은 점수는 같은 순위 |
| `domain/selection.py` | ratio / count / hiring_multiplier, 경계 동점 포함. `SelectionResult.selected` · `excluded` |
| `application/card.py` · `card.md.j2` | 카드 렌더러와 템플릿. `render_card(card) -> str`. 테스트 7건 (`backend/tests/unit/application/test_card.py`) |
| `application/ports.py` | `NotionWorkspace` — 읽기 전용 |
| `application/contracts.py` | `CardPublisher` · `CardGateway` — 임시 계약. 규칙은 §6 이고, 필드 이름은 `ports.py` 로 옮길 때 양쪽 리뷰로 굳힌다 |
| `application/cards/` | `publishing.py` (`CardPublishingService` — 본문 해시 · 발행 판단 · 선별 맞추기), `models.py` (요청 · 결과 타입) |
| `infrastructure/notion/` | `rest.py` (읽기 클라이언트와 쓰기 클라이언트를 가른다. 429 는 모든 요청을, 502 / 503 / 504 는 GET · DELETE 만 다시 시도한다), `server.py` (읽기 도구 셋, 발행 도구 다섯은 `card_writes` 를 켤 때만), `client.py` (`NotionWorkspace`), `card_writer.py` · `card_gateway.py` · `mapper.py` · `schema.py` · `blocks.py` (카드 발행) |

약속 코드에서 카드가 기댈 수 있는 것과 없는 것:

- `Fact` 에는 원문 구절 · 서류 종류 · 근거 ID 가 있다. 쪽 번호는 없다.
- `CriterionResult` 에는 소유자 · 등급 · 상태 · 이유 · 들어온 이의 · 마지막 회차가 있다. 회차별 이견 기록 전체는 `ApplicantState` 에만 있어 카드에 싣지 못한다.
- 보상 참고는 값 (`result.salary`) 과 조회 상태 (`result.salary_status`: pending · success · not_applicable · failed) 가 함께 온다. 값은 success 일 때만 있다. 조회 실패는 시스템 원인 (`issues`) 에 넣지 않으므로 순위와 카드 발행을 막지 않는다.
- `results_version` 은 `BatchState` 에만 있고 `Card` 에 없다. 값을 무엇으로 할지 (해시인지 시각인지) 도 아직 정하지 않았다. 카드 본문에 싣지 않는다.
- 공개 main 에는 `selection_version` 과 `results_version` 을 채우는 코드가 아직 없다. 그래프가 `Card` 를 만들 때 선별 정책의 `version` 을 `selection_version` 에 넣는다.
- 순위에 들지 못한 지원자 (시스템 원인 · 대표 점수 없음) 는 `Card` 를 만들 수 없다. 이 DB 에 넣지 않고 별도의 사람 검토 경로로 보낸다 (§8).

## 3. A. Notion DB 속성 (15개)

| 속성 | 타입 | 출처 | 관리 | 값 | 용도 |
|---|---|---|---|---|---|
| 이름 | title | `application.name` | 자동 | 실제 이름 | 식별 |
| 트랙 | select | `application.track` | 자동 | 신입 / 경력 | 필터 |
| 순위 범위 | select | `rank.scope` | 자동 | 신입 / 경력 / 전체 | 그룹 |
| 순위 | number | `rank.rank` | 자동 | 같은 점수는 같은 순위 | 정렬 |
| 대표 점수 | number | `result.score.value` | 자동 | 0 ~ 100 | 비교 |
| 기준 확인율 | number | `result.score.coverage` | 자동 | 0 ~ 100 | 점수 해석 |
| 포트폴리오 | checkbox | `application.portfolio_submitted` | 자동 | 제출 여부 | 확인 |
| 이력서 원본 | rich_text | `application.resume_ref` | 자동 | 원본 위치 | 원문 열기 |
| 현재 선별 | checkbox | `SelectionResult.selected` 에 있는가 | 자동 | 새 카드는 true | 현재 대상 필터 |
| HR 결정 | select | 인사팀 입력 | 인사팀 | 미검토 / 면접 진행 / 보류 / 미진행 | 검토 상태 |
| HR 결정 사유 | rich_text | 인사팀 입력 | 인사팀 | 빈 값 | 판단 기록 |
| 배치 ID | rich_text | `batch_id` | 자동 | 실제 ID | 배치 조회 · 중복 방지 |
| 지원서 ID | rich_text | `application.id` | 자동 | 실제 ID | 원본 연결 · 중복 방지 |
| 자동 내용 해시 | rich_text | 카드 본문 Markdown 의 해시 | 자동 | 결정론적 | 변경 감지 |
| 발행 갱신일 | date | 발행 성공 시각 | 자동 | 실제 시각 | 이력 |

- **기준 확인율**은 등급이 확정된 기준의 가중치 비중이다. 가능성이나 신뢰도가 아니다. v2 의 "근거 커버리지" 는 "근거가 충분한가" 로 읽히고, 코드에 따로 있는 미결 항목 (근거 커버리지 하한) 과도 이름이 겹쳐 바꿨다.
- **카드 키를 따로 두지 않는다.** 배치 ID 와 지원서 ID 두 속성이 같은 페이지를 찾아 중복을 막는다.
- **선별 버전은 속성으로 두지 않는다.** 선별 정책 판은 본문 08 에 실리고, 본문이 바뀌면 해시가 바뀐다.
- **이력서 원본**의 형식 (Drive 파일 ID 인지 주소인지) 은 아직 정하지 않았다. 주소로 정해지면 타입을 url 로 바꾼다.
- 인사팀 기본 View 에는 앞의 9개와 HR 속성 2개를 보이고, 뒤의 4개 (배치 ID · 지원서 ID · 해시 · 갱신일) 는 숨긴다.
- HR 결정은 카드를 처음 만들 때만 "미검토" 로 넣는다. 그 뒤의 갱신에서는 HR 속성 둘을 요청에 넣지 않는다.
- 가능 점수 범위, 기준별 등급, Unknown, 보상 참고, 모델 · 프롬프트 판은 속성이 아니라 본문에 싣는다.

View 는 넷을 둔다: 현재 선별 · 검토 대기 · 재선별 제외 이력 · 시스템 관리. View 를 API 로 만들 수 있는지는 검증하지 않았다.

## 4. B. 카드 본문

### 4-1. 순서

위에서 아래로 "결론 → 까닭 → 확인할 것" 이다.

| 묶음 | 내용 | `Card` 의 어디에서 |
|---|---|---|
| 머리 | 이름 · 대표 점수 · 가능 범위 · 기준 확인율 · 순위와 트랙 · 포트폴리오 · 이력서 원본 | `application` · `result.score` · `rank` · `result.supplement` |
| 01 지원자 요약 | 확정된 기준을 등급이 높은 순으로, 그 기준의 첫 근거. 많아야 세 줄 | `result.criteria` · `result.facts[].claim` |
| 02 기준별 평가 | 기준마다 등급 · 상태 · 소유자 (네 칸 표) | `result.criteria` |
| 03 평가 근거 | 기준마다 이유와 근거 (사실 한 줄 + 원문 구절) | `result.criteria[].rationale` · `result.facts` |
| 04 평가자 간 합의 결과 | 기준마다 들어온 이의의 수 · 마지막 회차 · 상태, 이의의 내용 | `result.criteria[].challenges` · `round` |
| 05 Unknown 및 추가 확인 사항 | Unknown 기준 · 검토 필요 기준 | `result.score.unknown` · `unresolved` |
| 06 면접 질문 | 직무 · 문화 인터뷰 질문과 출처 · 근거 | `questions` |
| 07 보상 참고 | 조회 상태에 따른 한 줄 | `result.salary_status` · `result.salary` (일부만) |
| 08 재현 정보 | 배치 · 지원자 ID · 선별 정책 판 · 평가 정책 · 루브릭 · 모델 · 프롬프트 판 | `batch_id` · `selection_version` · `result.*_version` · `model_name` · `prompt_versions` |

### 4-2. 규칙

- **요약은 새로 쓰지 않는다.** 장부의 사실 한 줄을 옮긴다. 등급이 같은 기준은 C1 → C5 순서다. 같은 사실이 두 번 뽑히면 한 번만 싣는다. LLM 을 다시 부르지 않는다.
- **근거는 빠짐없이, 한 번씩.** 사실은 처음 나온 기준에서 원문 구절과 함께 인용하고, 뒤의 기준에서는 번호로만 가리킨다. 어느 기준에도 쓰이지 않은 사실 (질문만 가리키는 근거 포함) 은 "그 밖의 근거" 에 싣는다.
- **보상 참고는 조회 상태에 따른 한 줄이다.** 금액 · 넘은 폭 · 위 레벨과의 비교는 싣지 않는다.

  | `salary_status` | 카드에 찍히는 줄 |
  |---|---|
  | success | 참고 레벨 L3 · 희망 기본급이 가정 밴드 안에 있다. / … 상한을 넘는다. |
  | not_applicable | 가정 밴드에 견줄 수 없다. 희망 기본급과 연차를 면접에서 확인한다. |
  | failed | 보상 참고를 조회하지 못했다. 재조회가 필요하다. |
  | pending | 보상 참고를 아직 조회하지 않았다. |

  재시도는 지원자 그래프 안에서 끝내므로, 보상 참고 노드가 돈 지원자의 카드에는 pending 이 나오지 않는다.
- **포트폴리오는 한 줄이다**: 미제출 / 제출 · 보충 실행함 / 제출 · 보충 실행 안 함 / 제출 · 보충 실패.
- **합의는 평균이 아니다.** 기준의 소유자가 등급을 매기고 다른 평가자는 근거를 단 이의만 낸다는 것을 04 의 첫 줄에 적는다.
- **넓은 표를 쓰지 않는다.** 표는 네 칸까지다. 이유와 원문 구절처럼 긴 글은 표 밖에 둔다.
- 지원자 서류에서 온 글과 LLM 이 쓴 글은 줄바꿈을 공백으로, `|` 를 `\|` 로 바꿔 한 줄에 가둔다. 표나 제목을 끼워 넣지 못한다 (테스트로 확인).

### 4-3. 예시 (합성 데이터 · 실제 렌더러의 모양)

```markdown
# 평가 카드 — 지원자 A

서류 평가를 정리한 참고 자료다. 결정과 사유는 인사팀이 카드 속성에 적는다.

| 대표 점수 | 가능 범위 | 기준 확인율 |
| --- | --- | --- |
| 85.0 | 51.0 ~ 91.0 | 60.0% |

- 순위: 경력 2위 (트랙 경력)
- 포트폴리오: 제출 · 보충 실행함
- 이력서 원본: (원본 위치)

기준 확인율은 등급이 확정된 기준의 가중치 비중이다. 가능성이나 신뢰도를 뜻하지 않는다.

## 01. 지원자 요약

확정된 기준 가운데 등급이 높은 순으로, 그 기준의 첫 근거를 옮겼다.

- RAG 기반 사내 문서 검색 구축 · 업무 시스템 연동 (C1 직무 적합 · F1)
- 평가 지표를 정하고 응답 품질 실험을 반복 (C3 실행 · 개선 사이클 · F3)
- 검색 응답 시간 30% 개선 (C2 임팩트 근거 · F2)

## 02. 기준별 평가

등급: 1 키워드 나열 · 2 수행 · 3 수치 있는 성과 · 4 반복된 성과. 등급이 없는 기준은 상태를 본다.

| 기준 | 등급 | 상태 | 소유자 |
| --- | --- | --- | --- |
| C1 직무 적합 | 4 | 확정 | (평가자) |
| C2 임팩트 근거 | 3 | 확정 | (평가자) |
| C3 실행 · 개선 사이클 | 4 | 확정 | (평가자) |
| C4 설계 · 검증 판단 | — | Unknown | (평가자) |
| C5 현장 안착 · 협업 | — | 검토 필요 | (평가자) |

## 03. 평가 근거

### C1 직무 적합

이유: AI 서비스 구현과 외부 시스템 연동 경험이 확인된다

**F1** (이력서 · 프로젝트) RAG 기반 사내 문서 검색 구축 · 업무 시스템 연동
> RAG 기반 사내 문서 검색 시스템을 구축하고 업무 시스템과 연동했습니다.

### C2 임팩트 근거

이유: 개선 성과가 수치로 제시됐다

**F2** (포트폴리오 · 성과) 검색 응답 시간 30% 개선
> 검색 응답 시간을 기존 대비 30% 개선했습니다.

(C3 ~ C5 는 같은 모양)

## 04. 평가자 간 합의 결과

두 평가자의 점수를 평균하지 않는다. 기준의 소유자가 등급을 매기고, 다른 평가자는 근거를 단 이의만 낸다.

| 기준 | 들어온 이의 | 마지막 회차 | 상태 |
| --- | --- | --- | --- |
| C1 직무 적합 | 없음 | 1 | 확정 |
| C2 임팩트 근거 | 없음 | 1 | 확정 |
| C3 실행 · 개선 사이클 | 없음 | 1 | 확정 |
| C4 설계 · 검증 판단 | 없음 | 1 | Unknown |
| C5 현장 안착 · 협업 | 1건 | 2 | 검토 필요 |

- **C5 에 들어온 이의** (해석 · 제안 등급 2 · 근거 F3): 실험 기준을 팀이 함께 쓰게 한 것은 협업이다

## 05. Unknown 및 추가 확인 사항

Unknown 과 검토 필요 기준은 대표 점수에 넣지 않았고 가능 범위에만 들어 있다.

- Unknown 기준: C4 설계 · 검증 판단
- 검토 필요 기준: C5 현장 안착 · 협업

## 06. 면접 질문

### 직무 인터뷰

- RAG 설계에서 견준 대안과 최종 선택의 이유는 무엇인가요? (Unknown · C4)
- 실제 사용자의 피드백을 반영해 바꾼 사례가 있나요? (검토 필요 · C5 · 근거 F3)

### 문화 인터뷰

- 이해관계자의 요구가 서로 다를 때 어떻게 조율했나요? (문화 가치)

## 07. 보상 참고

가정 밴드에 견준 참고 정보다. 점수 · 순위 · 선별에 쓰지 않았다. 금액은 싣지 않는다.

- 참고 레벨 L3 · 희망 기본급이 가정 밴드 안에 있다.

## 08. 재현 정보

- 배치 (배치 ID) · 지원자 ID (지원자 ID)
- 선별 정책 판 (판)
- 평가 정책 (판) · 루브릭 (판)
- 모델 (모델 이름) · hr-agent v2 · tech-lead v3
```

## 5. 렌더링과 Notion 변환

```mermaid
flowchart TD
  D["Domain Card"] --> A["Application 렌더러<br/>render_card(card)"]
  A --> M["카드 Markdown"]
  M --> H["본문 해시"]
  M --> P["CardPublisher Port"]
  H --> P
  P --> N["Infrastructure<br/>Markdown → Notion 블록"]
  N --> C["MCP Client"]
  C --> S["자체 MCP Server"]
  S --> R["Notion REST API"]
  R --> DB["DEV / PROD DB"]
  M --> W["Presentation 웹"]
```

- **렌더러는 하나다.** `application/card.py` 의 `render_card(card)` 가 Markdown 을 낸다. 같은 `Card` 는 언제나 같은 글자를 낸다 (프롬프트 판은 이름 순으로 찍는다). 해시는 이 글자에서 계산한다.
- **Infrastructure 가 변환할 Markdown 은 아래 일곱 가지뿐이다.** 템플릿이 이것만 쓰도록 맞췄다.

  | 요소 | 쓰임 | Notion 블록 |
  |---|---|---|
  | `#` · `##` · `###` | 제목 · 묶음 · 기준 | heading_1 · 2 · 3 |
  | 문단 | 안내 문장 · 이유 | paragraph |
  | `- ` 목록 (한 단계) | 요약 · 질문 · 재현 정보 | bulleted_list_item |
  | `> ` 인용 (한 줄) | 원문 구절 | quote |
  | 표 (네 칸까지) | 점수 요약 · 기준별 평가 · 합의 | table + table_row |
  | `**굵게**` | 근거 ID · 이의 머리 | rich text bold |
  | 역슬래시를 붙인 세로줄 | 칸 안에 든 세로줄 글자 | 세로줄 글자로 되돌린다 |

  겹친 목록, 링크, 코드 블록, 구분선, HTML 은 쓰지 않는다. 템플릿에 새 요소를 넣을 때는 이 표와 변환기를 함께 고친다.
- Notion API 가 Markdown 을 그대로 받는지는 공식 문서로 확인한다. 받으면 변환기 없이 넘긴다. 지금 구현은 변환기 (`infrastructure/notion/blocks.py`) 를 쓴다 — `2025-09-03` 판에는 문서화된 Markdown 요청이 없다고 보았다.
- Notion 의 요청 한도 (글자 덩이 하나의 길이, 한 요청에 넣는 블록 수) 를 넘지 않게 나눠 보낸다. 근거가 많은 카드는 블록이 100개를 넘을 수 있다. 정확한 한도는 공식 문서로 확인한다.
- 웹은 같은 Markdown 을 HTML 로 바꿔 보인다. 바꾸는 쪽이 HTML 이스케이프를 한다 — 원문 구절에 태그가 적혀 있을 수 있다.

## 6. C. CardPublisher 계약

`NotionWorkspace` (읽기) 는 그대로 두고 쓰기 포트를 따로 둔다. 아래 규칙이 계약이다. 지금 프로토콜은 임시 계약 `application/contracts.py` 에, 규칙의 구현은 `application/cards/publishing.py` (`CardPublishingService`) 에 있다. `application/ports.py` 로 옮길 때 입력 · 반환 타입의 필드 이름을 양쪽 리뷰로 굳힌다 (옮기는 때는 Architecture Guide §7 의 협의 항목이다).

```python
class CardPublisher(Protocol):
    async def publish(self, request: CardPublishRequest) -> CardPublishResult: ...
    async def reconcile_selection(
        self, request: SelectionSyncRequest
    ) -> SelectionSyncResult: ...
```

- `publish` 의 입력: `Card`, 카드 Markdown, 본문 해시. 반환: 페이지 ID · 주소, 한 일 (created / updated / unchanged), 본문 해시.
- `reconcile_selection` 의 입력: 배치 ID 와 지금 선별된 지원자 ID 목록 (`SelectionResult.selected` 를 모은 것). 선별에서 빠진 지원자는 새 `Card` 가 없으므로 이 호출이 "현재 선별" 을 끈다.
- 토큰과 DB ID 는 MCP 서버 안에만 둔다.

| 조건 | 동작 |
|---|---|
| 배치 ID + 지원서 ID 인 카드가 없다 | 새로 만든다. HR 결정은 "미검토" |
| 있고, 본문 해시가 같고 "현재 선별" 이 켜져 있다 | 아무것도 하지 않는다 |
| 있고, 본문 해시가 다르다 | 본문과 자동 속성을 고친다. HR 속성은 요청에 넣지 않는다 |
| 선별에서 빠졌다 | 카드를 지우지 않는다. "현재 선별" 만 끈다 |
| 다시 선별됐다 | 같은 카드를 쓴다. 본문 해시가 같아도 본문과 자동 속성을 다시 써서 "현재 선별" 을 켠다. 카드의 내용은 같고 쓰기 요청만 는다 |

**버전을 따로 견주지 않는다.** 순위 · 순위 범위 · 선별 정책 판 · 평가 결과는 모두 본문에 찍히므로, 무엇이 바뀌든 해시가 달라진다.

**`BatchState.cards` 와의 관계.** `cards` (지원자 ID → 카드 주소) 는 "이미 카드가 있는가" 를 그래프가 아는 수단이다. 주소가 있으면 새로 만들지 않고, 고칠지는 위 표가 정한다. `state.py` 의 주석이 그렇게 적혀 있다.

**MVP 에서 하지 않는 것.**

- PostgreSQL 발행 기록 테이블. `cards` 가 체크포인트에 남고, 중복은 발행 전에 배치 ID + 지원서 ID 로 조회해 막는다. 생성 응답을 잃었을 때도 같은 조회로 찾아 이어 간다.
- 같은 배치의 재선별 둘이 동시에 도는 경우. 배치마다 재선별은 한 번에 하나만 돌린다. 그래서 "오래된 요청이 최신을 덮어쓰는" 순서 규칙을 두지 않는다.
- 같은 카드가 둘 발견되면 자동으로 지우지 않고 오류로 알린다.

오류 처리: 429 는 Retry-After 를 따르고, 일시적 서버 오류는 횟수를 정해 다시 시도하고, 400 / 401 / 403 은 원인을 확인한다. 실패하면 발행 단계만 다시 한다. 평가 LLM 을 다시 부르지 않는다.

## 7. D. DB 초기화와 검증

공통 스키마 정의 → 환경과 대상 확인 → 지금 스키마와 비교 → dry-run → 승인 뒤 빠진 속성만 추가 → 다시 검증. 있는 속성을 지우거나 타입을 바꾸지 않는다. select 의 선택지까지 보려면 `describe_target` 이 이름 · 타입 말고 선택지도 돌려줘야 한다.

파일 구조 (PR #22 뒤):

```
backend/src/job_matching/
  domain/                          # 고치지 않는다
  application/card.py              # 설계 · 로직 담당 — render_card
  application/card.md.j2           # 설계 · 로직 담당 — 카드 템플릿
  application/contracts.py         # CardPublisher · CardGateway 임시 계약 (ports.py 로 옮길 때 양쪽 리뷰)
  application/cards/models.py      # 발행 요청 · 결과 타입
  application/cards/publishing.py  # 해시 · 발행 판단 · 선별 맞추기
  infrastructure/notion/rest.py    # 읽기 클라이언트 · 쓰기 클라이언트
  infrastructure/notion/server.py  # 읽기 도구 셋 · 발행 도구 다섯 (card_writes 를 켤 때만)
  infrastructure/notion/client.py  # NotionWorkspace (읽기)
  infrastructure/notion/card_writer.py    # 서버 쪽 쓰기 — 자동 속성만, 해시는 마지막에
  infrastructure/notion/card_gateway.py   # CardGateway 구현 (MCP 클라이언트)
  infrastructure/notion/mapper.py  # 발행 요청 → 속성 · 블록
  infrastructure/notion/schema.py  # 속성 15개의 정의 · 비교
  infrastructure/notion/blocks.py  # Markdown → 블록 (§5 의 일곱 요소)
  wiring.py                        # 발행은 아직 연결하지 않았다
```

DEV 에서 합성 데이터로 볼 것: 스키마 적용과 재적용, 생성, 같은 카드 다시 발행 (변화 없음), 본문 변경, HR 값 보존, 선별 제외와 재포함, 생성 응답 유실 뒤 재시도, 일부 실패, 스키마 불일치, DEV / PROD 격리, 카드에 금액과 보충 내역이 없는지. DEV 를 통과한 뒤 따로 승인받아 PROD 에 적용한다.

진행 순서:

1. 설계 · 로직 담당 — 카드 렌더러 · 템플릿 · 테스트 (끝남. `cards` 주석은 PR #20 에 들어갔다).
2. 그래프 · 연동 담당 — `CardPublisher` 포트 · MCP 도구 · REST 쓰기 · 블록 변환 · 스키마 초기화 (구현은 PR #22 에 들어갔다. wiring 연결과 `ports.py` 이관이 남았다).
3. 함께 — DEV 검증.

## 8. 확정한 것과 뒤로 미룬 것

확정 (2026-12-13):

| 항목 | 확정 내용 |
|---|---|
| 속성 15개와 선택지 | §3 그대로 |
| 카드 템플릿의 위치 | `application/` (`card.py` · `card.md.j2`). Notion 발행과 웹이 함께 import 한다 |
| 순위에 들지 못한 지원자 | 이 DB 에 넣지 않는다. 사람 검토 경로로 보낸다 |
| `selection_version` 을 채우는 곳 | 그래프가 `Card` 를 만들 때 선별 정책의 `version` 을 넣는다 |
| 갱신 판단 | 본문 해시 하나로 한다. 버전과 요청 순서를 따로 견주지 않는다 (§6) |
| 발행 기록 | MVP 에서는 `BatchState.cards` 와 발행 전 조회로 한다. PostgreSQL 발행 기록 테이블은 두지 않는다 |

뒤로 미룬 것:

| 항목 | 지금 | 다시 볼 때 |
|---|---|---|
| 사람 검토 목록을 보일 곳 | 정하지 않았다 (웹 화면 또는 별도 DB) | 화면 설계 때 |
| 이력서 원본의 형식 | Drive 파일 ID (가정) | 주소로 정해지면 속성 타입을 url 로 |
| 가능 범위가 겹칠 때 | Domain 은 `pending` | 순위는 그대로 싣고 범위를 함께 보인다. 따로 협의 |
| `results_version` | 값의 정의를 정하지 않았다 | 정해지면 속성으로 둘지 본다 |
| 쪽 번호 | `Fact` 에 없다 | 파서 연동 뒤 |
| 합의의 회차별 기록 | 평가 결과에 없다 | MVP 는 마지막 결과와 들어온 이의만 |
| PostgreSQL 발행 기록 | MVP 밖 | 동시 발행을 다루게 될 때 |

## 9. 구현 요청문 (발행 쪽 코딩 에이전트용)

요청할 때의 글 그대로 둔다. 이 요청으로 만든 발행 구현은 PR #22 에 들어갔고, 지금 파일의 자리는 §2 · §7 을 본다.

> 최신 main, AGENTS.md, CONTRIBUTING.md, guides/ 를 확인하고 이 설계서를 기준으로 Notion 카드 발행의 구현 계획을 쓴다. 승인 전에는 코드 수정 · 커밋 · 푸시 · PR 생성 · DB 쓰기를 하지 않는다.
>
> 카드 본문은 이미 있는 `application/card.py` 의 `render_card(card)` 가 만든다. 렌더러 · 템플릿 (`card.md.j2`) · `domain/` 은 고치지 않는다. 본문을 바꿔야 하면 멈추고 담당자에게 알린다. 본문을 만드는 데 LLM 을 부르지 않는다.
>
> `domain/state.py` 의 `Card` · `EvaluationResult` · `BatchState` · `SelectionResult` 와 기존 포트, Notion REST / MCP client / server, 공통 MCP, wiring, 설정, 테스트를 검토한다. 없는 데이터나 정책 값을 만들어 넣지 않는다.
>
> §3 의 속성 15개를 `Card` 와 선별 결과에 매핑한다. 본문 해시는 `render_card` 의 출력에서 계산한다. 인사팀 속성 둘은 카드를 처음 만들 때만 넣고 그 뒤로는 요청에 넣지 않는다. 비공개 정책 값 · 보상 밴드 금액 · 개인정보를 공개 코드와 로그에 남기지 않는다.
>
> 자체 Streamable HTTP MCP 를 유지한다. REST API `2025-09-03` 이 Markdown 을 그대로 받는지와 요청 한도를 공식 문서로 확인한다. 받지 않으면 §5 의 일곱 요소만 Notion 블록으로 바꾼다. `NotionWorkspace` 는 그대로 두고 `CardPublisher` 포트, MCP 도구, REST 쓰기를 더한다. 발행 도구는 그래프의 코드가 부르며 LLM 에이전트의 도구로 내놓지 않는다.
>
> §6 의 표대로 만든다: 배치 ID + 지원서 ID 로 먼저 찾고, 없으면 만들고, 본문 해시가 다르면 고치고, 선별에서 빠진 카드는 "현재 선별" 만 끈다. 버전을 따로 견주지 않는다. PostgreSQL 발행 기록과 동시 재선별은 이번 범위가 아니다. `BatchState.cards` 는 "있으면 새로 만들지 않는다" 로 읽는다.
>
> 스키마 정의와 dry-run 초기화 스크립트, 선택지까지 보는 스키마 검사, Fake Notion 과 DEV 합성 데이터 테스트를 계획한다. PROD 변경은 따로 승인받기 전에 하지 않는다. Ruff · uv · CI · 계층 의존 규칙을 지킨다.
>
> 먼저 낼 것: 코드 분석, 속성 매핑표, 구현할 수 없는 항목, 협의할 것, 바꿀 파일, 포트의 입력 · 반환 타입, MCP / REST 확장, 중복 · 재시도 설계, 단계별 구현 · 테스트 계획, 위험. 승인 뒤 구현한다.

## 10. 검증 범위

- 확인한 것: 공개 main 의 관련 소스, 스키마 문서, 통합 설계와의 대조. 카드 렌더러는 테스트 7건 (여덟 묶음의 순서 · 요약 규칙 · 사실이 한 번씩 인용되는지 · 판정 문구와 가산 표시가 없는지 · 보상은 조회 상태별 한 줄 · 질문이 없을 때 · 서류의 글이 표와 제목을 깨지 못하는지) 이 통과한다. 팀 main 의 계층 검사는 application 의 Jinja2 사용을 막지 않는다.
- 확인하지 않은 것: Notion 쓰기 권한, Markdown 을 그대로 받는지, 요청 한도의 정확한 값, View 자동화. 포트의 입력 · 반환 타입은 `ports.py` 로 옮길 때 굳힌다.
- 구현 반영 (2026-12-13): 공개 main `b70a1f0` 의 `application/contracts.py` · `application/cards/` · `infrastructure/notion/` 을 읽고 맞췄다. 발행 코드는 단위 테스트로만 확인했고, DEV Notion 에 실제로 쓰는 검증은 하지 않았다.
- 이 문서를 쓰면서 팀 저장소의 코드와 Notion DB 는 바꾸지 않았다.
