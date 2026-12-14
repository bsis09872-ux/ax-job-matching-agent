# Architecture Guide

두 사람이 같은 구조와 인터페이스를 기준으로 병렬 개발하기 위한 안내다.
공통 규칙은 [AGENTS.md](../AGENTS.md)가 기준이고, 이 문서는 구조와 계약을 설명한다.

> 표기: **구현** = 저장소에 코드와 테스트가 있음 · **예정** = 설계만 있고 코드 없음.
> 예정 항목을 구현된 것으로 다루지 않는다.

## 1. 전체 폴더 트리

```text
ax-job-matching-agent/
├── .github/
│   ├── scripts/                 check_policy.py, check_pr.py
│   ├── workflows/               ci.yml (Code Quality), repository-policy.yml (Repository Policy)
│   └── pull_request_template.md
├── backend/
│   ├── README.md
│   ├── src/job_matching/
│   │   ├── domain/                              구현 (state.py, eval_weights.py, consensus.py,
│   │   │                                              ranking.py, selection.py, salary_band.py)
│   │   ├── application/
│   │   │   ├── ports.py                         구현
│   │   │   ├── tracing.py                       구현 (RunTracer 포트, 기본 NoTracing)
│   │   │   ├── card.py, card.md.j2              구현 (카드 렌더러와 템플릿)
│   │   │   ├── deep_agent.py                    구현
│   │   │   ├── evidence_exploration.py          구현 (Deep Agent 조건부 호출·재검증, 기본 비활성)
│   │   │   ├── contracts.py                     임시 계약 (미합의 포트 — 합의되면 ports.py로)
│   │   │   ├── models/salary.py                 구현 (보상 재조회 정보 SalaryRetry — 상태는 domain의 salary_status)
│   │   │   ├── cards/                           구현 (models.py, publishing.py — 발행 규칙, 본문은 card.py)
│   │   │   ├── graph/                           구현 (batch.py, applicant.py, consensus.py, state.py, runtime.py,
│   │   │   │                                          judges.py — 평가자·충돌 검토, questions.py — 예상 질문, wiring 미연결,
│   │   │   │                                          exploration.py — Deep Agent 탐색 연결, 기본 비활성)
│   │   │   └── use_cases/                       구현 (policies.py, batch.py, batch_report.py — 화면용 결과 JSON,
│   │   │                                              batch_status.py — 저장된 배치 상태 읽기)
│   │   ├── infrastructure/
│   │   │   ├── mcp/                             구현 (client.py, server.py, errors.py — MCP 공통)
│   │   │   ├── drive/                           구현 (google_drive.py, google_drive_mcp.py, source.py — MCP 기본, Drive API 보완)
│   │   │   ├── salary_mcp/                      구현 (server.py, client.py)
│   │   │   ├── notion/                          구현 (rest.py, server.py, client.py — 읽기 전용,
│   │   │   │                                          schema.py, mapper.py, blocks.py, card_writer.py,
│   │   │   │                                          card_gateway.py — 카드 쓰기, 승인 전 미연결)
│   │   │   ├── checkpoint/postgres.py           구현 (LangGraph PostgreSQL checkpointer)
│   │   │   ├── private/policy_loader.py         구현
│   │   │   ├── langfuse/                        구현 (prompts.py, client.py · tracing.py — 메타데이터만 보내는 실행 추적, 기본 꺼짐)
│   │   │   ├── deep_agents/                     구현 (null_explorer.py — 기본, explorer.py · sdk.py — Deep Agents 어댑터,
│   │   │   │                                          기본 비활성, 켜면 설정 출처 합의 전까지 시작 차단)
│   │   │   ├── parsers/kordoc_parser.py         구현 (KorDoc PDF 파서 — 운영 조립에서 Markdown, OCR 끔)
│   │   │   ├── llm/openai_chat.py               구현 (OpenAI 채팅 모델, Responses API)
│   │   │   ├── privacy/rule_masker.py           구현 (규칙 기반 개인정보 마스킹)
│   │   │   ├── cards/local_files.py             구현 (로컬 폴더 카드 저장소 — Notion 쓰기 승인 전)
│   │   │   └── persistence/                     예정
│   │   ├── presentation/                        api/ 구현 (FastAPI 배치 API), preview.py · templates/ (Jinja2 화면 미리보기), web/ 예정
│   │   ├── shared/                              구현 (config.py, errors.py, aio.py)
│   │   ├── wiring.py                            구현
│   │   ├── mcp_servers.py                       구현 (자체 MCP 서버 진입점)
│   │   ├── checkpoints.py                       구현 (체크포인트 테이블 관리 명령)
│   │   ├── notion_schema.py                     구현 (Notion 카드 DB 속성 dry-run · DEV 추가 명령)
│   │   ├── drive_auth.py                        구현 (팀원별 Drive OAuth 인증·연결 검증 명령)
│   │   ├── demo/                                구현 (합성 데이터 로컬 배치·serve.py 합성 API 서버 — 운영 경로에서 쓰지 않음)
│   │   ├── evaluate.py                          구현 (실제 평가 배치 명령)
│   │   └── serve.py                             구현 (배치 API 서버 진입점)
│   └── tests/
│       ├── conftest.py                          오프라인 가드
│       ├── fixtures/policy/                     가짜 정책 값 (실제 정책 파일과 같은 이름·모양)
│       ├── unit/…                               계층별 단위 테스트
│       └── test_architecture.py                 계층 import 규칙
├── internal/                    Private Docs submodule (gitlink)
├── lab/  guides/
├── AGENTS.md  CLAUDE.md  CONTRIBUTING.md  README.md
├── compose.yaml                 로컬 PostgreSQL
└── pyproject.toml  uv.lock  ruff.toml  .python-version  .env.example  .gitignore  .gitmodules
```

예정 폴더는 실제 코드가 들어갈 때 만든다. 빈 폴더나 형식적인 placeholder를 미리 만들지 않는다.
`compose.yaml`은 로컬 PostgreSQL만 띄운다([Local PostgreSQL Guide](local-postgres-guide.md)). Dockerfile은 실행 컨테이너가 필요해지는 PR에서 추가한다.

## 2. 계층별 책임

| 계층 | 책임 | 의존 가능 |
|---|---|---|
| domain | 공유 상태 스키마, 근거 장부·평가 출력·평가 결과 모델, 합의 규칙(출력 검증·이견 판별·집계), 점수와 가능 점수 범위(불확실성) 계산, 순위, 선별, 보상 참고 밴드 — 순수 모델과 함수 | 표준 라이브러리, pydantic |
| application | 포트(Protocol), Deep Agent 계약, LangGraph 그래프·노드·라우팅·서브그래프, 유스케이스 | domain, langgraph, langchain-core |
| infrastructure | Drive API·MCP, Notion MCP, 보상 참고 MCP, 문서 파서, LLM 클라이언트, Deep Agents SDK, PostgreSQL checkpointer, Langfuse, 정책 로더 | domain, application.ports, 외부 SDK |
| presentation | FastAPI REST, Jinja2 화면, 요청·응답 스키마. REST와 화면은 같은 유스케이스를 쓴다 | application, domain |
| shared | 설정, 공통 예외, 진입점용 이벤트 루프 실행(`aio.run`) | 표준 라이브러리, pydantic-settings |
| wiring | 설정에 따라 구현체를 골라 포트에 주입 | 전부 |
| mcp_servers | 자체 MCP 서버 진입점. `.env`를 `override=False`로 읽고 wiring으로 앱을 만들어 실행 | wiring, shared |
| checkpoints | 체크포인트 테이블 관리 명령(`setup`, `check`). `.env`를 `override=False`로 읽는다 | wiring, shared, infrastructure.checkpoint |
| notion_schema | Notion 카드 DB 속성 비교 명령. 기본 dry-run(DEV·PROD), `--apply`는 DEV에서 빠진 속성·선택지를 추가하고 PROD는 쓰기 잠금으로 거부한다([Notion Schema Guide](notion-schema-guide.md)). `.env`를 `override=False`로 읽는다 | wiring, shared, infrastructure.notion |
| drive_auth | Drive OAuth 인증·확인·연결 검증 명령(`login`, `check`, `verify`). `infrastructure/drive/google_drive.py`의 `authenticate`를 재사용하고 브라우저 동의와 터미널 승인 단계만 넘긴다 | wiring, infrastructure.drive, shared |
| evaluate | 실제 평가 배치 명령(`run`, `resume`, `show`). `wiring.open_evaluation_deps`로 운영 협력자를 조립하고 카드는 기본 로컬 폴더, `--publisher notion`이면 `wiring.build_card_publisher`로 Notion MCP 서버에 쓴다. 결과는 `synthetic: false`인 `BatchReport`다([Evaluation Run Guide](evaluation-run-guide.md)) | wiring, application, infrastructure.cards, shared |
| serve | 배치 API 서버(`python -m job_matching.serve`). `evaluate`와 같은 준비·조립 함수(`evaluate.prepare_production_run`·`open_production_graph`·`add_run_options`)를 써서 듣기 전에 설정을 검증하고, lifespan에서 한 번 열어 `presentation/api`의 앱에 넘긴다. 루프백 기본, uvicorn worker 하나([API Serving Guide](api-serving-guide.md)) | wiring, evaluate, application, presentation.api, infrastructure.mcp.client, shared |
| demo | 합성 지원자와 결정론적 대역으로 실제 그래프·유스케이스를 돌리는 로컬 배치 명령(`run`, `resume`, `show`, `schema`). 결과는 `synthetic: true`인 `BatchReport` JSON이다 | wiring, application, domain, shared |

의존 방향과 금지 import는 `backend/tests/test_architecture.py`가 검사한다. `wiring`, `mcp_servers`, `checkpoints`, `drive_auth`, `demo`, `evaluate`, `notion_schema`, `serve`는 조립 계층이라 어느 계층도 import하지 않는다. 운영 조립 모듈(`wiring`, `mcp_servers`, `checkpoints`, `drive_auth`, `evaluate`, `notion_schema`, `serve`)은 `demo`를 import하지 않는다.

## 3. 실행 흐름과 LangGraph · Deep Agents 경계

```text
배치 그래프
  접수 → 지원자마다 Send → 지원자 서브그래프 결과 수집 → 순위 → 선별 → 예상 질문 → 카드 발행 → 인사팀 전달

지원자 서브그래프
  수집 → 파싱 → 개인정보 마스킹 → 근거 추출 → 근거 장부 검증
  → 합의 서브그래프
       독립 평가(병렬) → 출력 검증 → 이견 판별 → 유형별 경로
         · 이견 없음 · 평가 축이 달라 생긴 차이 → 집계
         · 사실 충돌 → 원문 재검증 → 소유자 재평가
         · 해석 충돌 → 쟁점 정리 → 소유자 재평가
             (복잡한 근거 충돌만) Deep Agent → 반환 근거 검증 → 소유자 재평가
         · 정보 부족 → Unknown 유지 · 보충
         · 정책 충돌 → 사람 확인 · 동일 배치 재적용
         · 시스템 오류 → 재처리
         · 회차 한도까지 풀리지 않은 기준 → 등급을 비우고 "검토 필요"
  → (Unknown ∧ 포트폴리오 제출 ∧ 보충 한도 안) 포트폴리오 보충 → 해당 기준만 합의 재진입
  → 점수·가능 범위 → 평가 결과
```

- 서비스는 합격·불합격을 정하지 않는다. 평가 결과에 판정 필드가 없고, 선별은 설정된 상위 지원자를 근거와 함께 넘기는 일이다. 절대 점수 기준(합격선)은 두지 않는다.
- 기준마다 소유자(평가자)가 하나다. 소유자만 등급을 매기고, 다른 평가자는 근거를 단 이의(Challenge)만 낸다. 소유권은 정책 데이터가 정한다. 이견 유형과 경로의 짝은 `domain.state.ROUTES`가 기준이다.
- Unknown은 지원자 쪽 원인(서류에 그 내용이 없음)에만 쓴다. 시스템 원인(파싱·근거 장부·평가 출력·정책·발행)은 Unknown이나 0점으로 바꾸지 않고 `SystemIssue`로 남긴다. 시스템 원인이 남은 결과는 순위에서 빠져 사람 검토로 간다(`EvaluationResult.rankable`).
- 보상 참고 조회가 어떻게 끝났는지는 `EvaluationResult.salary_status`(`pending`·`success`·`not_applicable`·`failed`)로 남긴다. `salary` 값은 `success`일 때만 있다. 조회 실패는 `SystemIssue`로 올리지 않는다. 참고 정보가 없다는 이유로 지원자를 순위에서 빼지 않기 위해서다. 재시도는 지원자 그래프 안에서 끝내고, 저장된 평가 결과를 나중에 고치지 않는다.
- LangGraph가 메인 오케스트레이터다. Deep Agent는 합의 서브그래프 안에서만, 근거 탐색이 필요하다고 판단된 경우에만 호출한다.
- 포트폴리오 보충과 Deep Agent 호출은 별개다. 보충은 Unknown이 트리거이고 합의 밖의 외부 루프다.
- 구체적인 호출 조건, 횟수, 예산 값은 정책으로 정한다. 아직 확정되지 않았다(§7).

### 그래프 구현 — `application/graph/` (구현, 협력자는 Mock)

```text
배치 (batch.py)       intake ─Send─▶ applicant ─▶ rank ─▶ select ─Send─▶ questions ─▶ dispatch_cards ─Send─▶ publish ─▶ reconcile
지원자 (applicant.py) intake ─▶ extract ─▶ salary ─▶ consensus ─▶ settle ─▶ (supplement ─▶ consensus) ─▶ finalize
합의 (consensus.py)   tech_lead ∥ hr_agent ─▶ detect ─▶ (review ─▶ detect)* ─▶ aggregate
```

- 그래프는 domain 함수(`consensus.*`, `eval_weights.finalize`, `ranking`, `selection`)를 노드로 잇기만 한다. 판단·점수·순위·선별 로직을 새로 두지 않는다.
- 아직 합의되지 않은 협력자(문서 수집·파서·마스킹·근거 추출·평가자·충돌 검토·질문)는 `application/contracts.py`의 임시 Protocol로 받는다. 평가자(3.3)는 `graph/judges.py`의 `Judge`가 `EvaluatorAgent`를, Screening/Chair(3.7)는 같은 파일의 `Reviewer`가 `ConflictReviewer`를, 예상 질문(3.10)은 `graph/questions.py`의 `QuestionDrafter`가 `QuestionWriter`를 구현한다(모델과 프롬프트를 주입받는다. wiring의 `build_model_collaborators`가 셋에 같은 모델을 넣는다). Deep Agent(3.9)는 `GraphDeps.exploration`이 있을 때만 합의 서브그래프에 연결된다(아래 "그래프 연결"). 기본은 `None`이고 그래프 테스트는 Mock으로 돈다.
- 수집 → 파싱 → 마스킹은 한 노드 안에서 끝난다. 원본 PDF와 마스킹 전 텍스트는 State와 체크포인트에 들어가지 않는다.
- 시스템 원인은 `SystemIssue`로 남고 그 지원자는 `finalize`로 바로 간다(Unknown·0점으로 바꾸지 않음). 출력 검증·장부 검증 실패는 `output_fix_attempts`만큼 다시 요청한 뒤 시스템 원인이 된다.
- 포트폴리오 보충 뒤에는 Unknown 기준만 합의에 다시 들어가고, 회차는 이어서 센다.
- 재시도 횟수·백오프·재요청 횟수·모델 이름은 `GraphSettings`로 주입한다. 코드 기본값은 없다(값은 §7).
- 정책은 `use_cases.policies.load_policies()`가 네 파일을 한 번에 검증한 `PolicyBundle`로 받는다.
- 운영 조립: `wiring.open_evaluation_deps(...)`가 `GraphDeps`를 만든다. 문서 수집은 Drive(MCP 기본), 파서는 KorDoc(`build_kordoc_parser`), 마스킹은 `RuleBasedMasker`, 근거 추출(`application/evidence.FactExtractor`, #36)·평가자·충돌 검토·질문은 OpenAI 모델(`build_chat_model`)과 Langfuse 프롬프트다. 보상 참고와 카드 발행은 호출자가 넘긴다(`evaluate`는 기본 로컬 폴더, `--publisher notion`은 승인 뒤). 여섯 프롬프트는 문서를 열기 전에 조회해 없으면 환경변수 이름과 함께 멈춘다(`wiring.require_prompts`). 대역으로 대체하지 않는다. 설정은 Drive·KorDoc을 열기 전에 검사한다.
  - 모델: `JOB_MATCHING_LLM_PROVIDER`(openai), `JOB_MATCHING_LLM_MODEL`, `JOB_MATCHING_LLM_REASONING_EFFORT`, `OPENAI_API_KEY`. 코드 기본값은 없고 `.env.example`에 합의값(gpt-6-luna, medium)을 둔다. SDK 재시도는 끄고 그래프의 `llm_retry`가 맡는다. 제공자 쪽 저장은 끈다(`store=False`).
  - 프롬프트 이름: `JOB_MATCHING_PROMPT_EXTRACTION`·`_TECH_LEAD`·`_HR_AGENT`·`_SCREENING`·`_CHAIR`·`_QUESTIONS`. 이름은 미정이라 기본값이 없다.
  - 마스킹 계약: `PIIMasker.mask(text, kind=, applicant_name=)` — 이름은 `Application`에만 있으므로 그래프가 넘긴다(제안, 계약 검토 대상).
  - KorDoc: `JOB_MATCHING_KORDOC_NODE_PATH`·`_CLI_PATH`·`_TIMEOUT_SECONDS`(기본값 없음), `_OUTPUT`(markdown), `_OCR`(off), `_MAX_WORKERS`(1).
- 조립: `wiring.build_policy_bundle(policy_dir)`, `wiring.build_graph(deps, settings, checkpointer)`, `wiring.open_drive_document_source(api_fallback=)`(MCP 기본 DocumentSource). 나머지 협력자의 실제 어댑터는 아직 연결 전이라, 로컬 실행은 `job_matching.demo`가 `GraphDeps` 필드마다 대역을 넣고 `demo_deps(files, **real)`로 실제 어댑터를 하나씩 바꿔 끼운다([Local Demo Batch Guide](local-demo-batch-guide.md)).
- 화면용 결과는 `use_cases.batch_report.build_batch_report(state, synthetic=)`가 만드는 `BatchReport`(`report_version` "1")다. 보상은 레벨과 상태만, 카드 본문은 선별 지원자만 담는다. 필드 구성은 UI와 합의 전 제안이다.

**thread · 재개 규칙 (제안, `use_cases/batch.py`)**
- 배치 실행 하나가 thread 하나다: `batch:{posting_id}:{batch_id}`. 지원자 서브그래프는 그 안의 checkpoint namespace에 저장된다.
- 이미 체크포인트가 있는 thread는 다시 시작하지 않는다. 다른 입력은 새 batch_id를 쓴다.
- 시작할 때 정책 내용 해시를 State(`policy_versions`)에 남기고, 다른 정책으로 재개하려 하면 거절한다.
- `resume_batch`는 같은 thread를 입력 없이 이어 간다. 끝난 지원자·질문·카드는 다시 하지 않는다.
- 한 thread에는 유스케이스(`start_batch`·`resume_batch`·`retry_publishing`·`refresh_salary`)가 한 번에 하나만 돈다. 실행 중인 thread에 다른 호출이 오면 `BatchBusy`로 거절한다. 이 보호는 프로세스 안에서만 유효하므로, 워커 프로세스를 여럿 띄우려면 DB 잠금이 필요하다(§7).
- `retry_publishing`은 `select` 바로 다음으로 다시 들어간다. 질문이 없는 선별 지원자(질문 생성 실패)만 질문을 다시 만들고, 선별 카드를 모두 발행 서비스에 넘긴다(본문 해시가 같은 카드는 그대로, 바뀐 카드만 갱신). 재평가·재순위·재선별은 없다.
- 체크포인트 직렬화는 허용 타입 목록(`application.graph.state.CHECKPOINT_TYPES`)만 되살린다(`wiring.build_checkpoint_serde`).

**보상 참고 (Salary C안) — 그래프 연결**
- 조회 결과는 domain의 `salary_status`(`SalaryStatus`)로 남는다(§3 위 원칙). 그래프의 `salary` 노드가 `ApplicantState.salary_status`를 정하고, `finalize`가 `EvaluationResult.salary_status`로 옮긴다.
  - `not_applicable`: 희망 기본급을 쓸 수 없거나 연차를 모름. 조회하지 않는다.
  - `failed`: 제한된 재시도 뒤 실패. `SystemIssue`가 아니고 `rankable`·점수·순위·선별에 영향이 없다.
  - `pending`: 실행 중에만 쓴다. 조회 전에 멈춘 지원자는 `finalize` 앞에서 `not_applicable`로 닫으므로 최종 결과에 남지 않는다.
- 재시도 횟수·오류 유형·조회 입력은 application의 `SalaryRetry`(`salary_retry`, 배치는 `salary_retries`)에 둔다. 보상 결과를 따로 중복 저장하지 않는다.
- 평가가 끝난 뒤 `refresh_salary`가 `failed`인 지원자만 다시 조회한다(제안, §7 협의). 저장된 결과를 고치지 않고, `salary`·`salary_status`만 다른 새 결과를 `results`에 추가한다(append-only, 마지막 결과가 최신). 이전 결과, 점수·순위·선별, 정책 버전은 그대로이고 카드 본문만 바뀐다.
  - 순서: 체크포인트(새 결과·`salary_retries`)를 먼저 저장하고, 카드는 그 State로 그래프의 발행 단계(`dispatch_cards`부터)가 만든다. 발행 중 중단되면 `resume_batch`, 발행 실패는 `retry_publishing`으로 복구하며, 조회를 다시 하지 않는다. 카드가 State보다 앞서는 일이 없다.
- `results_version`은 보상 필드(`salary`, `salary_status`)를 빼고 계산하므로 재조회로 바뀌지 않는다. 카드 본문 해시는 바뀐다.

**카드 발행 ([Notion Card Design](../lab/docs/notion-card-design.md) §6 구현, 승인 전 미연결)**
- 본문은 공통 렌더러 `application/card.py`의 `render_card(card)`가 만든 Markdown이고, 자동 내용 해시는 그 Markdown의 해시다(`cards/publishing.py`). `selection_version`은 선별 정책의 `version`이다.
- 발행 규칙(`CardPublishingService`): 배치 ID + 지원서 ID로 먼저 찾고, 없으면 만들고, 본문 해시가 같고 현재 선별이면 그대로, 다르면 고친다. `reconcile`은 선별에서 빠진 카드의 "현재 선별"만 끄고 카드는 지우지 않는다. 버전·요청 순서는 따로 견주지 않고, PostgreSQL 발행 기록은 두지 않는다. `BatchState.cards`의 URL은 "있으면 새로 만들지 않는다"로 읽는다.
- 생성 응답이 유실되면 다음 발행이 조회로 찾아 이어 쓴다. 생성·갱신은 해시를 비운 속성 → 본문 → 해시 포함 자동 속성 순서로 써서, 중간에 실패한 카드는 다음 발행에서 다시 쓴다. 같은 배치 ID + 지원서 ID 카드가 둘 이상이면 삭제하지 않고 오류로 보고한다.
- 같은 배치를 동시에 재선별하는 경우는 범위 밖이다(한 thread 한 실행, 위 `BatchBusy`).
- Notion 쓰기는 자체 MCP 서버의 카드 도구(`find_card`·`list_batch_cards`·`create_card`·`update_card`·`set_card_selection`)로 한다. 서버를 `card_writes=True`로 만들 때만 등록된다(`NOTION_MCP_CARD_WRITES`, 기본 false). PROD는 `NOTION_PROD_WRITES_ENABLED`(기본 false)가 없으면 서버가 시작하지 않고, 스키마가 설계와 다르면 카드 도구가 쓰지 않는다. HR 속성(HR 결정·사유)과 HR 메모 영역은 자동 갱신에서 쓰지 않는다.
- DB 초기화: `check_card_schema`(dry-run, 읽기 전용) → 승인 → `apply_schema(confirm=True)`(누락 속성·선택지 추가만, 삭제·타입 변경 없음) → 재검사. 명령은 `python -m job_matching.notion_schema`(기본 dry-run, `--apply`는 DEV)다. 타입은 자동으로 바꾸지 않는다(별도 마이그레이션). PROD 쓰기는 `prod_writes_enabled=True`를 조립 계층이 넘길 때만 열리고 기본은 잠김이다(`apply_schema`, `CardWriter`, `create_server(card_writes=True, environment=...)`). 카드 도구는 스키마에 빠진 속성이나 타입 불일치가 있으면 쓰지 않는다([Notion Schema Guide](notion-schema-guide.md)).

### Deep Agent 계약 — `application/deep_agent.py` (구현)

| 타입 | 내용 |
|---|---|
| `ExplorationBudget` | max_steps, timeout_seconds, max_tokens, allowed_tools. 값은 정책 데이터에서 온다 (기본값 없음) |
| `EvidenceRequest` | application_id, criterion_id, issue, allowed_documents(해당 지원자의 마스킹 문서만), known_fact_ids, budget |
| `EvidenceFindings` | status(found / not_found / budget_exhausted / failed / disabled), evidence, note, usage |
| `CandidateEvidence` | document_ref, quote(원문), claim |
| `usable_evidence()` | FOUND이고 예산 안이며 허용 문서에서 나온 근거만 돌려준다 |

- 모든 계약은 알 수 없는 필드를 거부한다. 등급, 점수, 순위, 선별, 발행 필드는 없다.
- 반환 근거는 domain의 근거 장부 검증을 통과해야 반영된다. 쓸 근거가 없으면 Unknown 또는 검토 필요 상태를 그대로 둔다.
- 비활성(기본)일 때는 `NullEvidenceExplorer`가 `disabled`를 돌려주므로 그래프는 Deep Agent 없이 끝까지 돈다.
- SDK 어댑터는 `infrastructure/deep_agents/explorer.py`의 `DeepAgentEvidenceExplorer`다 (구현, **기본 비활성**, 그래프 연결은 아래 "그래프 연결"). `deepagents`는 선택 의존성 `deep-agents`(`uv sync --extra deep-agents`)로만 설치되고, `sdk.deep_agent_factory(model)`이 지연 import한다. 기본 설치와 CI에는 들어가지 않는다.
  - 도구는 요청한 지원자의 허용 문서(`allowed_documents`)만 읽는 `list_documents`·`read_document`·`search_documents` 셋뿐이다. 문서는 주입한 `MaskedDocumentSource`에서 요청의 `application_id`로만 꺼내고, 마스킹되지 않은 문서가 있으면 모델을 부르지 않고 `failed`로 끝낸다. SDK가 붙이는 todo·파일·셸·서브에이전트 도구는 `ExplorationGuard` 미들웨어가 모델에 보이지 않게 하고, 호출되면 `failed`로 끝낸다.
  - 예산: 모델 호출과 도구 호출을 각각 한 step으로 센다. 토큰은 모델이 보고한 `usage_metadata.total_tokens`의 합이고, 보고가 없으면 `failed`(fail-closed). 시간은 탐색 전체에 건다. 한도를 넘으면 `budget_exhausted`, 모델·도구·프롬프트·범위 오류는 `failed`이며 note는 고정 문구다(문서 원문·비밀값 없음).
  - 반환 근거는 허용 문서의 원문에 글자 그대로 있는 인용만 남긴다. 그 뒤에도 그래프의 `usable_evidence`와 domain 근거 장부 검증을 거친다.
  - 프롬프트는 `PromptProvider`로 받는다(이름은 생성자 인자, 원문은 Langfuse). 요청 값은 데이터(JSON)로 따로 넘긴다.
  - 협의 항목: 호출 조건·횟수, 예산 값과 그 정책 파일 위치, 허용 도구 목록, step 정의, 프롬프트 이름·변수, 문서 참조(`document_ref`) 형식과 `MaskedDocumentSource`의 포트 승격 여부.
- 실행 시간·토큰·비용 추적은 `RunTracer`(`application/tracing.py`)로 기록한다. 유스케이스가 그래프 실행마다 tracer의 config(callbacks·metadata)를 붙이고 끝나면 flush한다. 기본은 `NoTracing`이고, Langfuse 어댑터는 입력·출력·오류 메시지를 보내지 않는다([Langfuse Guide](langfuse-guide.md) §8).

### Deep Agent 조건부 호출 — `application/evidence_exploration.py` (구현, 기본 비활성)

- `decide(case, settings, used)`는 결정론적 함수다. 트리거 허용 → 대상 기준 → 근거 부족(연결된 사실 수 ≤ `max_linked_facts`) → 지원자별 호출 한도 → 배치 호출 한도 → 배치 토큰 예산 순서로 검사하고, 모두 통과할 때만 `explore`를 돌려준다. 트리거 후보는 사실 충돌·해석 충돌·정보 부족·unknown·검토 필요이며, 정책 충돌·시스템 오류는 `ROUTES`대로 사람 확인·재처리로 가므로 후보에서 뺐다.
- `ExplorationSettings`는 `GraphSettings`처럼 기본값이 없다. 값은 모두 주입해야 하고, `ConditionalExplorer(explorer)`처럼 설정 없이 만들면 어떤 경우에도 탐색기를 부르지 않는다(`disabled`).
- `ExplorationQuota`(배치당 하나)는 호출 전에 호출 1회와 `budget.max_tokens`를 예약하고, 끝나면 보고된 토큰으로 정산한다. 오류·시간 초과처럼 사용량을 모르면 예약분을 그대로 쓴 것으로 본다. `disabled` 응답은 환불한다. 잠금이 있어 State에 넣지 않고 프로세스 메모리에 둔다. 체크포인트 재개 때는 그래프가 State의 기록으로 다시 채운다(아래).
- 반환 근거는 포트 구현을 믿지 않고 다시 검증한다: 요청이 이 지원자의 것인지, `usable_evidence` 통과(FOUND·예산 안·허용 문서), 이 지원자의 마스킹된 문서가 있는지, 인용이 원문에 글자 그대로 있는지. 하나라도 어긋나면 버리고 `rejected`로 센다. 남는 근거가 없으면 기준 상태는 그대로다. 탐색기의 note는 넘기지 않는다(고정 문구만).
- 문서 참조 형식이 정해지기 전까지 `LedgerDocuments`는 근거 장부의 서류 종류(이력서·포트폴리오)를 참조로 쓴다.
- **미결정** (값을 코드로 정하지 않는다): 호출 조건(허용 트리거, 근거 부족 기준 `max_linked_facts`), 대상 기준, 지원자별·배치별 호출 한도, 토큰·비용 예산(비용은 모델 단가가 정해져야 토큰에서 환산 가능), 호출 1회 시간 제한과 `ExplorationBudget` 값, 실패 처리(재시도 vs 사람 확인, `SystemIssue`로 올릴지), 모델 선택, 배치 한도가 찼을 때 병렬 지원자 사이 배분 순서, 검증된 근거를 `Fact`로 바꿀 때의 사실 종류(`kind`)·기준 연결(`links`) 지정.

### Deep Agent 그래프 연결 — `application/graph/exploration.py` (구현, 기본 비활성 · 운영 활성화 차단)

- `GraphDeps.exploration: GraphExploration | None = None`. `None`(기본)이면 합의 서브그래프를 예전과 똑같이 만든다(노드 `review` 하나, State·체크포인트에 탐색 키 없음).
- 연결되면 `review`를 나눠 Screening/Chair 메모 뒤, 소유자 재평가 전에 탐색 노드를 둔다. 각 단계가 따로 체크포인트된다.

  ```text
  detect ─▶ review(메모) ─▶ explore ─▶ reevaluate(소유자 재평가) ─▶ detect …
  ```

  지금 연결된 트리거는 재평가로 가는 충돌(사실 충돌·해석 충돌)뿐이다. `정보 부족`·`unknown`·`검토 필요`를 쓰려면 `settle` 뒤에 별도 위치가 필요하다(미결정). 판단 로직(`domain/`, `judges.py`)은 바꾸지 않았다.
- 탐색기는 지원자마다 그 지원자 근거 장부의 마스킹 문서로 만든다(`explorer_for(LedgerDocuments(지원자, 장부))`). 재검증(`verify`)도 같은 문서로 한다. 다른 지원자의 문서는 볼 수 없고, 그 글을 인용하면 버린다.
- 검증된 근거는 주입한 사실 분류기(`classify(case, evidence) -> FactLabel(kind, links)`)로 사실 종류와 기준 연결을 받아, 기존 번호 다음의 새 F 번호로 장부에 더한다. 장부를 새로 만들어 domain 검증을 다시 통과해야 하며, 기존 사실과 번호는 바뀌지 않는다. 검증에 실패하면 장부는 그대로이고 `rejected`로 남는다. 새 번호는 그 기준의 `ConflictReview.evidence_ids`에 붙어 소유자 재평가 요청으로 간다(domain 변경 없음). 등급은 소유자만 다시 매긴다.
- 결정마다 `ExplorationRecord`(지원자·회차·기준·결정·상태·호출 수·청구 토큰·추가된 사실 ID·고정 문구, 원문 없음)를 지원자 State `explorations`에 덧붙인다(체크포인트 허용 타입에 등록). 배치 그래프는 프로세스에서 처음 지원자를 돌릴 때 체크포인트(지원자 서브그래프 State 포함)의 기록으로 배치 `ExplorationQuota`를 채우므로, 재개해도 호출·토큰 수를 0부터 세지 않는다. 이미 기록된 탐색(같은 지원자·회차·기준)은 다시 부르지 않는다. 한계: 기록 전에 프로세스가 죽은 호출의 사용량은 남지 않는다. 여러 워커 사이 공유는 §7의 DB 잠금 문제와 같다.
- 추적: 탐색기는 `explore` 노드 안에서 돌기 때문에 그 노드의 RunnableConfig(콜백·메타데이터)가 LangChain 실행 문맥으로 에이전트까지 전달된다. 기존 `RunTracer`가 같은 메타데이터 전용 규칙으로 기록하며 탐색용 추적 경로는 따로 없다.
- **활성화 차단**: `JOB_MATCHING_DEEP_AGENT_ENABLED=true`이면 `wiring.build_graph_exploration`이 탐색 설정(`ExplorationSettings`), 사실 분류기, 프롬프트 이름(`JOB_MATCHING_PROMPT_EXPLORER`, 켜졌을 때만 필수), `deep-agents` extra(에이전트 팩토리를 주입하지 않을 때)를 모두 요구하고, 빠진 것을 전부 적은 `ConfigurationError`로 멈춘다. 대체값은 없다. 운영 경로(`open_evaluation_deps`)에는 탐색 설정과 분류기의 합의된 출처가 아직 없어서 켜면 항상 Drive·KorDoc·프롬프트 조회 전에 멈춘다. 테스트는 합성 값을 주입한다.
- 남은 결정: 탐색 설정 값과 그 정책 파일(이름·위치·`PolicyBundle` 포함 여부), 사실 분류 규칙(누가 kind·links를 정하는지 — 탐색기 제안 스키마 확장은 계약 변경), 탐색기 프롬프트 이름·변수와 Langfuse 등록, 실패(`failed`·`budget_exhausted`) 처리, 모델, 다른 트리거의 호출 위치, 배치 한도가 찼을 때 병렬 지원자 사이 배분.

## 4. 포트와 Public/Private 연결 — `application/ports.py` (구현)

| 포트 | 구현체 | 상태 |
|---|---|---|
| `PolicyProvider.load(name) -> PolicyDocument` | `infrastructure/private/policy_loader.FilePolicyProvider` | 구현 |
| `PromptProvider.get(name) -> Prompt` | `infrastructure/langfuse/prompts.LangfusePromptProvider` | 구현 |
| `EvidenceExplorer.explore(request) -> EvidenceFindings` | `NullEvidenceExplorer` / `infrastructure/deep_agents/explorer.DeepAgentEvidenceExplorer` | Null 구현(기본), 어댑터 구현 · 그래프 연결(`GraphDeps.exploration`), 운영 활성화는 설정 출처 합의 전까지 차단 |
| `SalaryReference.salary_band(years, base_pay) -> SalaryCheck` | `infrastructure/salary_mcp/client.SalaryMCPClient` | 구현 |
| `NotionWorkspace.check_connection() -> NotionStatus`, `.describe_target() -> dict[str, str]` | `infrastructure/notion/client.NotionMCPClient` | 구현 (읽기 전용) |
| 카드 발행(`CardPublisher`) | `application/cards/publishing.CardPublishingService` + `infrastructure/notion/card_gateway.NotionMCPCardGateway` | 구현, `wiring.build_card_publisher`로 연결(`evaluate --publisher notion`) (계약은 [Notion Card Design](../lab/docs/notion-card-design.md) §6. 지금은 임시 계약 `application/contracts.py`에 있고 `ports.py` 이관은 §7) |
| 문서 수집(`DocumentSource.fetch(ref) -> bytes`, 임시 계약 `application/contracts.py`) | `infrastructure/drive/source.DriveDocumentSource` | 구현, wiring 미연결 (아래 Google Drive MCP) |
| 문서 파서(`DocumentParser.parse(data, kind) -> str`, 임시 계약 `application/contracts.py`) | `infrastructure/parsers/kordoc_parser.KordocParser` | 구현, 운영 조립 연결 (Markdown·OCR 끔으로 합의, 제한 시간·워커 수 미결, [KorDoc Parser Guide](kordoc-parser-guide.md)) |
| `RunTracer.run_config(run)`, `.flush()` (`application/tracing.py`) | `NoTracing`(기본) / `infrastructure/langfuse/tracing.LangfuseRunTracer` | 구현, `wiring.build_run_tracer`로 연결(`JOB_MATCHING_TRACING_ENABLED`, 기본 false) |
| 체크포인트 (포트 없음, LangGraph `BaseCheckpointSaver`) | `InMemorySaver` / `infrastructure/checkpoint/postgres` (`AsyncPostgresSaver`) | 구현 (아래 체크포인트) |

**정책 (Public/Private)**
- 정책의 **모양**은 공개 domain 모델이 정의하고 `model_validate`로 검증한다. **값**만 비공개다.
- `PolicyDocument`는 이름, 원본 데이터, 내용 해시(version)를 가진다. 정책 파일 안에도 사람이 올리는 `version`이 있다. 평가 결과의 `policy_version`에 둘 가운데 무엇을 남길지는 정해지지 않았다(§7).
- `JOB_MATCHING_POLICY_DIR`가 비었거나, 폴더가 없거나 비어 있으면(submodule 미초기화) `PrivateResourceUnavailable`이 난다. 기본값 대체는 없다.
- `JOB_MATCHING_POLICY_DIR`의 상대경로는 실행 위치가 아니라 저장소 루트 기준이다(`wiring.resolve_from_root`). 로컬 값은 `internal/policy`다.
- `application/use_cases/policies.load_policy(provider, name, model)`가 문서를 모델로 검증하고 내용 해시를 함께 돌려준다. 불일치 오류에는 필드 위치와 오류 유형만 담는다. pydantic 원래 메시지는 입력값을 그대로 옮기므로 버린다. 파일 읽기·파싱·해시는 Provider가 맡는다.
- 정책 파일의 이름과 위치는 설계·로직 담당이 Private Docs에서 정한다. 파일 하나가 domain 모델 하나에 대응하고(감싸는 키 없음), 정책 모델에는 기본값이 없다. 빠진 키는 읽는 순간 오류다.

  | 정책 이름 | 검증하는 모델 | 담는 것 (값은 Private) |
  |---|---|---|
  | `fde-posting` | `domain.state.Posting` | 공고 요건(하는 일·자격요건·우대사항), 필수·선택 서류 |
  | `fde-evaluation-policy` | `domain.state.EvaluationPolicy` | 트랙별 기준 가중치, 기준 소유권, 평가 회차 한도, 포트폴리오 보충 한도, 글자 추출 실패 기준, 정책·루브릭 버전 |
  | `fde-selection-policy` | `domain.state.SelectionPolicy` | 선별 모드와 그 설정값, 순위 범위, 인원 올림 방식 |
  | `salary-band` | `domain.salary_band.SalaryBandPolicy` | 레벨별 시작 연차와 기본급 하한·상한, 입력 상한 |

  이 짝은 `backend/tests/unit/test_policy_contract.py`가 가짜 값 fixture로 검사한다.
- 정책에 가중치가 없는 트랙의 지원자는 점수 단계에서 시스템 원인(정책)으로 멈춘다. 다른 트랙의 가중치로 대신 계산하지 않는다.
- 같은 배치의 모든 지원자는 같은 정책 버전으로 평가한다.

**자체 MCP 서버 (Salary · Notion)**
- Python MCP SDK(`MCPServer`)로 만든 Streamable HTTP 서버다. 실행: `uv run python -m job_matching.mcp_servers salary|notion`.
- Local-first, Cloud-ready: 기본 바인드는 `127.0.0.1`이다. host·port·URL·토큰은 환경변수(`SALARY_MCP_*`, `NOTION_MCP_*`)로 받는다.
- Bearer 인증은 로컬에서도 필수다. 토큰은 서버마다 따로 두고 32자 이상이어야 한다. 루프백이 아닌 바인드는 `ALLOWED_HOSTS`를 지정해야 하고(DNS rebinding 보호), 루프백이 아닌 URL은 https만 받는다.
- 클라이언트는 허용 목록에 있는 도구만 쓰고, 입출력을 도구 스키마로 검증한다. 오류에는 제공자 메시지·입력값·토큰을 담지 않는다. 서버는 access log를 남기지 않는다.
- Salary: 도구 `salary_band(years, base_pay)`는 `domain.salary_band`를 그대로 감싸 `SalaryCheck`를 돌려준다. 밴드는 시작할 때 검증한 `salary-band` 정책에서 온다. 점수·순위·선별에 쓰지 않는다.
- Notion: 기본 도구는 `check_connection`, `describe_target`, `check_card_schema`이고 읽기 전용이다(`Notion-Version: 2025-09-03`, data source API). 카드 쓰기 도구는 §3 "카드 발행"을 따르고, 쓰기 요청은 `NotionWriteClient`(읽기 전용 `NotionRestClient`의 하위 클래스)에만 있다. 2025-09-03에는 Markdown 생성 API가 문서화되어 있지 않아(2026-03-11부터) Markdown을 블록 JSON으로 바꿔 보낸다.
  - `NOTION_ENV`가 dev/prod 쌍 하나를 고른다. 다른 쌍으로 대체하지 않는다.
  - Notion 토큰은 Notion MCP 서버 프로세스만 갖는다. `NOTION_MCP_AUTH_TOKEN`은 integration 토큰과 달라야 한다.
  - 대상 DB의 data source는 정확히 하나여야 한다. 카드 생성·수정은 [Notion Card Design](../lab/docs/notion-card-design.md)을 따라 구현했고 승인 전에는 연결하지 않는다.

**Google Drive MCP (지원서 읽기, 외부 서버)**
- Google의 원격 Drive MCP(`drivemcp.googleapis.com/mcp/v1`)를 MCP 프로토콜 2026-07-28로 쓴다. 서버는 상태를 두지 않아 요청마다 `_meta`로 클라이언트 기능을 받으므로, `server/discover`로 연결한다. 예전 `initialize` 연결은 승인(form elicitation) 기능을 전달하지 못해 `-32021`(MissingRequiredClientCapability)을 받는다. 다른 버전으로 협상되면 연결을 거절한다.
- 권한은 `drive.readonly` 하나다. 도구는 `search_files`·`get_file_metadata`·`download_file_content`만 허용하고, 모든 호출을 Drive API로 다시 확인한 폴더 직속 파일 목록 안으로 제한한다. 다운로드는 Drive API의 크기·MD5와 맞춰 본 뒤 메모리로만 넘긴다.
- 승인 요청은 자동으로 수락하지 않는다. 호출자가 `approver`를 넘기고, 기본값은 거절이다(`drive_auth verify --approve`만 터미널에서 사람에게 묻는다). 접근 토큰은 세션 중에도 메모리에서 갱신한다.
- 오류를 나눠 올린다: `ApprovalRequired`(-32021, 서버가 승인을 묻지 않음), `ApprovalDenied`(승인 거절), `AdminPolicyBlocked`(관리자 정책), `ListingIncomplete`(검색이 폴더 파일 일부를 빼고 돌려줌). 호출자 코드에서 난 오류는 세션이 감추지 않는다.
- 실측(2026-12): 로그인한 계정이 **소유한** 파일은 승인 없이 9/9 다운로드·해시 검증을 통과했다. 다른 계정이 소유하고 공유한 파일은 메타데이터 조회에 승인을 묻지만 다운로드는 묻지 않고 `-32021`로 거절된다. 그래서 MCP 경로는 폴더 소유 계정에서만 끝까지 동작한다. 근거: [Drive MCP Verification](../lab/docs/drive-mcp-verification.md).
- 경로 구분(`source.DriveDocumentSource`): MCP가 기본이다. `api_fallback=True`일 때만, MCP가 그 파일을 줄 수 없는 경우(`ApprovalRequired`, `ListingIncomplete`) 같은 토큰·같은 폴더 경계·같은 해시 검사로 Drive API를 쓴다. 승인 거절·관리자 차단·경계·인증 오류는 우회하지 않는다. 어느 경로로 받았는지 `served`에 남긴다.
- 운영 전제(제안, §7): 지금은 폴더 소유자 계정에서 MCP로 E2E를 검증하고, 팀원은 개인 OAuth를 유지하며 공유 폴더 접근이 막히면 Drive API로 보완한다. 서비스 인증의 중앙화는 뒤로 미룬다.

**체크포인트 (LangGraph)**
- 별도 포트를 두지 않고 LangGraph의 `BaseCheckpointSaver`를 쓴다. `wiring.build_checkpointer`가 앱 수명 동안 열고 닫는 async context manager로 넘기고, 그래프는 받은 것을 `compile(checkpointer=...)`에 넣기만 한다. application은 `langgraph.checkpoint.postgres`와 psycopg를 import하지 않는다.
- `JOB_MATCHING_CHECKPOINTER=memory|postgres`로 명시적으로 고른다. 미설정, `DATABASE_URL` 없는 postgres, 연결 실패, 테이블 없음·구버전은 모두 시작 단계 오류다. memory로 대체하지 않는다. memory는 프로세스가 끝나면 상태가 사라지므로 테스트와 일회성 실행용이다.
- postgres는 psycopg 비동기 연결 풀을 쓴다(`JOB_MATCHING_DB_POOL_*`, 연결 설정 `autocommit`·`dict_row`·`prepare_threshold=0`). 오류 메시지에 연결 문자열을 담지 않는다.
- 테이블은 앱 시작 때 만들지 않는다. `uv run python -m job_matching.checkpoints setup`이 만들거나 갱신하고(반복 실행 안전), `check`는 바꾸지 않고 확인만 한다.
- Windows에서 psycopg 비동기 모드는 Selector 이벤트 루프가 필요하다. 진입점은 `asyncio.run` 대신 `shared.aio.run`을 쓴다.
- 체크포인트에는 State가 그대로 저장된다(마스킹된 텍스트만). 암호화, 보관 기간은 정해지지 않았다(§7). `thread_id`는 §3의 제안을 따른다.
- 로컬 실행: [Local PostgreSQL Guide](local-postgres-guide.md). 클라우드 DB는 아직 쓰지 않는다.

**프롬프트 (Langfuse)**
- 운영 프롬프트는 Langfuse Prompt Management에만 있다. 저장소에 `prompts/` 폴더나 대체 문구를 두지 않는다.
- `LangfusePromptProvider`는 `JOB_MATCHING_PROMPT_LABEL`(기본 production)로 가져오고 name, version, template, config를 돌려준다.
- 가져오기 실패, SDK fallback, 지원하지 않는 placeholder는 `PromptUnavailable`이다.
- `Prompt.render(**variables)`가 `{{변수}}`를 채운다. 빠진 변수는 오류다.
- LLM 노드는 사용한 프롬프트의 이름과 버전을 State의 재현 기록에 남긴다.
- 테스트는 mock 클라이언트를 쓴다.

## 5. 공통 State와 노드 입출력 계약 (State 구현 · 그래프 뼈대 구현)

- 공유 상태 스키마는 `domain/state.py`에 있다 (구현). 두 사람의 경계 파일이다.
- 지원자 한 명을 평가하는 State(`ApplicantState`)와, 공고 하나의 지원서 묶음을 다루는 배치 State(`BatchState`)로 나뉜다. 지원자 그래프는 평가 결과를 남기고 끝나고, 순위·선별·질문·카드는 배치 그래프가 맡는다.
- 정책 값(트랙별 가중치, 기준 소유권, 회차·보충 한도, 글자 추출 실패 기준, 선별 설정, 보상 밴드)은 코드 상수가 아니라 정책 데이터에 있다. domain 함수는 정책을 인자로 받는다.
- 점수·합의 규칙·순위·선별·보상 밴드 계산은 domain의 순수 함수로 구현되어 있다. 보상 밴드는 Salary MCP가 도구로 감싼다(구현). 나머지 함수는 `application/graph/`가 노드로 잇는다(§3).

  | 단계 | domain 함수 | 하는 일 |
  |---|---|---|
  | 근거 장부 | `state.Ledger`, `state.add_facts()` | 만들어지는 순간 검사한다 — 마스킹 여부, 글자 추출 실패, 인용이 원문에 있는지, 사실 ID 중복 |
  | 출력 검증 | `state.output_issues()` | 평가자 출력의 위반(소유권, 장부에 없는 근거 ID, 사실 연결 누락)을 목록으로 낸다 |
  | 이견 판별 | `consensus.detect()` | 두 평가자의 출력에서 이번 회차의 이견을 기준별로 낸다 |
  | 재평가 대상 | `consensus.to_reevaluate()` | 소유자가 다시 평가할 이견을 고른다. 비어 있으면 조정을 끝내고 집계한다 |
  | 집계 | `consensus.aggregate()` | 기준마다 결과 하나(`CriterionResult`)를 낸다 |
  | 점수 | `eval_weights.finalize()` | 기준별 결과로 점수를 내고 평가 결과(`EvaluationResult`)를 조립한다 |
  | 순위 | `ranking.rank_batch()` | 순위 범위마다 대표 점수 순으로 줄 세운다. 같은 점수는 같은 순위다 |
  | 선별 | `selection.select_batch()` | 순위 범위마다 선별 결과와 감사 기록을 낸다. 경계 동점자는 모두 넣는다 |
  | 보상 참고 | `salary_band.salary_band()` | 연차와 희망 기본급으로 밴드와 넘은 폭을 낸다. 점수·순위·선별에 쓰지 않는다 |

- 점수는 대표 점수 하나와 최저·최고 가능 점수, Coverage로 낸다. Unknown과 검토 필요 기준은 대표 점수에서 빼고 가능 범위의 폭으로 드러낸다. 등급을 채워 넣지 않는다.
- 노드 계약 원칙
  - 노드는 State의 일부를 받아 바뀐 키만 돌려준다.
  - LLM 출력은 Pydantic 모델로 검증한 뒤 State에 넣는다. 검증 실패가 남으면 시스템 원인으로 기록한다.
  - 모든 등급·이의·질문은 근거 장부의 근거 ID를 가리킨다.
- 체크포인트 직렬화 허용 타입 목록은 스키마 모듈 경로를 기준으로 등록한다. 공통 타입은 `domain.state.CHECKPOINT_TYPES`, 그래프 전용 키의 타입은 `application.graph.state.CHECKPOINT_TYPES`가 더한다.
- 그래프만 쓰는 키(`focus`, `salary_retry`, `salary_retries`, `policy_versions`, 탐색이 연결됐을 때만 쓰는 `conflict_reviews`·`explorations`)는 `application/graph/state.py`의 하위 State에 둔다. 공통 State는 바꾸지 않는다.
- 필드 정의는 코드가 기준이다. 이 문서는 필드를 옮겨 적지 않는다.

## 6. 권장 개발 영역

| 영역 | 설계 · 로직 담당 | 그래프 · 연동 담당 |
|---|---|---|
| domain | 공유 상태 스키마, 점수·합의 판별·집계·순위·선별·보상 밴드 함수 | 사용 (호출 모양이 바뀌면 PR 본문으로 전달받는다) |
| 정책 데이터 | Private Docs의 정책 파일, 루브릭, Langfuse 프롬프트 원문, 정책 모델과 함께 바뀌는 공개 fixture | 로더, 정책 검증 유스케이스 |
| application/graph | 평가 노드(판단 규칙과 프롬프트 계약) | 그래프 뼈대, 서브그래프, 라우팅, Send, 재평가 연결, 체크포인트 |
| application | 카드 렌더러·템플릿 (`card.py`, `card.md.j2`) | 포트, 유스케이스, Deep Agent 호출 노드 |
| infrastructure | — | Drive, Notion, 보상 참고 MCP, 파서, LLM, PostgreSQL, Langfuse, Deep Agents 어댑터 |
| presentation | — | FastAPI, Jinja2 화면, API 스키마 |
| 공동 | `application/ports.py` 변경은 양쪽 리뷰. `domain/state.py`는 설계 · 로직 담당이 쓰고 그래프 · 연동 담당이 따른다 — 호출 모양이 바뀌면 PR 본문에 전 → 후와 영향 범위를 적는다 | |

## 7. 함께 확정해야 할 인터페이스

- 정책 버전 규칙 — 정책 파일 안의 version, 로더가 내는 내용 해시, submodule SHA 가운데 무엇을 재현 기록에 남기는가
- 노드별 재시도 횟수·백오프·재요청 횟수의 값(`GraphSettings`)과 사람 검토 경로를 API·카드에 보이는 방식
- 임시 계약(`application/contracts.py`)의 최종 모양과 `ports.py` 이관
- 포트폴리오 보충 뒤 회차가 `max_rounds`를 넘을 때의 해석(지금: 회차를 다 쓴 뒤 보충하면 `max_rounds`+1 회차에 한 번 재평가하고 검토 없이 집계, 보충으로 생긴 충돌은 `검토 필요`. 포트폴리오는 하나라 `max_supplements`가 2 이상이어도 보충은 한 번), 정책 충돌·시스템 오류를 `detect(given=...)`로 넘길 앞 단계
- 평가 뒤 독립 보상 재조회(`refresh_salary`) — §3 원칙과 Notion Card Design §4-2의 "재시도는 지원자 그래프 안에서 끝내고, 저장된 평가 결과를 나중에 고치지 않는다"와의 관계. 제안: 저장된 결과는 고치지 않고 보상만 다른 새 결과를 추가(append-only)하며 `results_version`은 보상 필드를 뺀다
- 순위에서 빠진 지원자(시스템 원인)의 사람 검토 경로 — 카드와 별도
- 근거 추출 노드와 기준 연결(links) 태깅의 담당
- 지원서 원본 위치 형식 (Drive 파일 ID 등)
- Drive 서비스 인증의 중앙화 — MCP는 폴더를 소유한 계정에서만 다운로드까지 된다. 운영 폴더를 어느 계정이 소유하고 백엔드가 어떤 인증으로 읽을지, Drive API 보완 경로를 운영에서도 켤지
- Deep Agent 호출 조건, 횟수, 예산 값, 허용 도구, 프롬프트 이름, 문서 참조 형식, 새 근거의 사실 종류·기준 연결 (어댑터·그래프 연결은 구현, 값과 출처가 정해질 때까지 운영 활성화 차단)
- 문서 파서 선택과 연동 방식, 글자 추출 실패 기준의 값(평가 정책의 `min_text_chars`)
- API 형태 (배치 실행, 재선별, 결과 조회)와 평가 결과 판 식별 방식 — 실행·조회·재개는 제안 구현([API Serving Guide](api-serving-guide.md)), 재선별은 유스케이스가 없어 미구현
- Notion 카드에서 뒤로 미룬 것 — [Notion Card Design](../lab/docs/notion-card-design.md) §8. 속성 15개, 본문 여덟 묶음, 발행 규칙, 템플릿 위치(`application/`)는 그 문서로 확정했다
- Langfuse 프롬프트 이름(평가자 둘·Screening·Chair·질문)과 등록 상태
- 마스킹 잔여 위험 — 이름표 없이 쓴 다른 사람 이름·주소, 개인 계정이 드러나는 링크(GitHub 등)를 가릴지. 지금은 규칙 기반이고 링크는 근거라 남긴다
- 근거 추출 프롬프트의 담당과 변수(`posting`, `criteria`, `document_kind`, `document`, `known_fact_ids`, `feedback`)
- 루브릭 문구(등급 설명·기준 정의)의 자리와 `rubric_version`의 관계
- 트랙 분류 기준 — 지금은 접수 때 들어온 값을 그대로 쓴다
- 가능 점수 범위가 겹칠 때의 선별 처리, 검토 필요 기준을 범위에 넣는 방식
- 체크포인트 암호화와 보관 기간, `thread_id` 규칙(지원자·실행 식별), State에 원문 대신 마스킹 텍스트·참조만 둘지. `thread_id`는 §3의 제안이 있다
- 여러 워커 프로세스에서 같은 thread를 막는 DB 잠금(지금은 프로세스 안 `BatchBusy`만)

이 항목들은 합의 전까지 코드로 확정하지 않는다.

**영민 님과 협의할 항목** (코드는 기본값 없이 주입받거나 제안 상태로 둔다)

- Deep Agent 호출 정책 — 호출 조건, 대상 기준, 횟수·예산·시간 제한, 실패 처리, 모델, 검증된 근거의 사실 종류·기준 연결 규칙 (그래프는 연결됐지만 설정·분류기를 주입받기 전에는 켜지지 않는다)
- 마스킹 계약 — `PIIMasker.mask(text, kind=, applicant_name=)` (제안)
- Tracing 프롬프트 메타데이터 — 모델 호출부(`graph/judges.py`, `graph/questions.py`, `application/evidence.py`)에서 `prompt_name`·`prompt_version`을 넘길지
- 보상 재조회 정책 — `refresh_salary`의 append-only 결과와 카드 설계 §4-2의 관계

**추후 디벨롭** (이번 통합 범위 밖)

- Jinja2 버전 변경 (현재 버전 유지), FastAPI 화면·API 확장, 배포
- 다중 Worker 실행과 thread DB 잠금
- Drive 서비스 인증 중앙화
