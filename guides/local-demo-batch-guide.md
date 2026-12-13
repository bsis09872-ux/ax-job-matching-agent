# Local Demo Batch Guide

합성 지원자 12명(경력 8, 신입 4)으로 실제 LangGraph 배치 그래프와 유스케이스(`start_batch`, `resume_batch`)를 끝까지 돌리고,
화면에서 그대로 쓸 수 있는 결과 JSON(`BatchReport`)을 만드는 방법이다.

> 데모 결과는 평가가 아니다. 협력자(파서·마스킹·근거 추출·평가자·충돌 검토·보상·질문·카드 저장소)가 모두
> 결정론적 대역이고, 지원자와 정책도 공개 테스트용 가짜 값이다. 결과 JSON에는 항상 `"synthetic": true`가 들어간다.

## 1. 실행

```bash
uv run --locked python -m job_matching.demo run                       # 새 배치, JSON을 stdout으로
uv run --locked python -m job_matching.demo run --batch-id demo-1 --out report.json
uv run --locked python -m job_matching.demo show --batch-id demo-1    # 저장된 배치를 다시 보기
uv run --locked python -m job_matching.demo resume --batch-id demo-1  # 멈춘 배치 이어 가기
uv run --locked python -m job_matching.demo schema                    # BatchReport JSON Schema
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--checkpointer` | `memory` | `postgres`이면 `DATABASE_URL`의 로컬 PostgreSQL에 저장한다. `show`·`resume`을 다른 프로세스에서 쓰려면 `postgres`가 필요하다 ([Local PostgreSQL Guide](local-postgres-guide.md)) |
| `--policy-dir` | `backend/tests/fixtures/policy` | 공개 가짜 정책. 다른 폴더를 주면 그 정책으로 돈다. 비공개 정책 폴더를 줄 때는 결과 JSON을 공개 저장소에 올리지 않는다 |
| `--salary` | `demo` | `mcp`이면 실제 보상 참고 MCP(`SALARY_MCP_URL`, `SALARY_MCP_TOKEN`)를 쓴다. 승인된 로컬 서버에서만 쓴다 |

- `.env`는 `override=False`로 읽는다. 기본 설정(`memory`, `demo`)은 네트워크·Google·LLM·Notion을 쓰지 않는다.
- 카드는 메모리 저장소에만 발행되고 URL은 `local://demo-cards/...`이다. Notion에는 쓰지 않는다.

## 2. 합성 지원자

| ID | 확인하는 화면 경로 |
|---|---|
| D01 | 일반 선별 |
| D02 | 포트폴리오 보충으로 Unknown 기준 채움 (`supplement: "ran"`) |
| D03 | 평가자 간 이견 → 충돌 검토 |
| D04 | 희망 총보상만 기재 → `salary_status: "not_applicable"` |
| D05 | 보상 조회 실패 → `salary_status: "failed"` (순위·선별 영향 없음) |
| D06 | 신입 (가중치 없는 정책이면 `정책` 이슈로 제외) |
| D07 | 본문이 너무 짧음 → 제외(`파싱` 이슈) |
| D08 | Unknown 기준이 남아 점수가 범위로 표시 |
| D09 | 소유자가 이의를 받아들이지 않아 충돌이 남음 → 기준 `검토 필요`(`score.unresolved`) |
| N01 | 신입 일반 평가 |
| N02 | 신입 Unknown 범위 점수 |
| N03 | 신입 `검토 필요` |

D06·N01~N03은 신입 트랙이다. 평가 정책에 신입 가중치가 있어야 점수가 나고, 없으면 `정책` 이슈로 제외된다.
공개 가짜 정책(`backend/tests/fixtures/policy`)에는 신입·경력 가중치가 모두 있어(#34) 고정 샘플에서 트랙마다 순위·선별이 나온다.
비공개 정책 폴더를 `--policy-dir`로 줘도 된다(결과는 커밋하지 않는다).

연락처는 대역 마스킹으로 지워지고, 원문은 State·체크포인트·결과 JSON에 들어가지 않는다.

## 3. 화면에서 쓰기

- 고정 샘플: [backend/tests/fixtures/demo/batch-report.json](../backend/tests/fixtures/demo/batch-report.json).
  `run --batch-id demo-sample`의 결과와 같고, 테스트가 매번 다시 만들어 비교한다. 템플릿 개발에는 이 파일을 쓴다.
- 구조는 `schema` 명령의 JSON Schema가 기준이다. 주요 필드:
  - `counts`, `selections[]`(범위별 n·목표·선별 수)
  - `applicants[]`: `status`(`selected`·`not_selected`·`excluded`), `rank`, `score`, `salary_status`·`salary_level`(금액 없음),
    `supplement`, `risks`·`questions`(개수), `card_url`·`card_markdown`(선별 지원자만), `issues[]`
  - `batch_issues[]`
- 정렬: 순위 있는 지원자가 먼저(트랙은 신입 → 경력 순, 트랙 안에서는 순위 순), 그 뒤 순위 없는 지원자.
- 필드 구성은 UI와 합의 전 제안(`report_version: "1"`)이다. 바꾸면 버전을 올리고 샘플을 다시 만든다.

## 4. 실제 협력자로 바꾸기

`job_matching.demo.demo_deps(files, **real)`은 `GraphDeps` 필드마다 대역을 넣고, 키워드로 준 필드만 실제 어댑터로 바꾼다.

```python
deps = demo_deps(files, salary=wiring.build_salary_reference(SalaryMCPSettings()))
graph = wiring.build_graph(deps, settings, checkpointer)
```

어댑터가 준비되면 wiring에 운영 조립 함수를 두고 데모 대역을 쓰지 않는다. 운영 조립 모듈이 `demo`를 import하지 않는지는
`backend/tests/test_architecture.py`가 검사한다. `GraphSettings` 값(재시도·재요청 횟수, 모델 이름)은 데모 전용 값이며 운영 값은 미정이다.
