# API Serving Guide

평가 배치를 HTTP로 시작·조회·재개하는 FastAPI 진입점이다(WBS 5.1).
CLI(`python -m job_matching.evaluate`)와 같은 그래프·유스케이스·체크포인트를 쓰고, 결과는 같은 `BatchReport` v1이다.

| | 합성 서버 (`python -m job_matching.demo.serve`) | 실제 서버 (`python -m job_matching.serve`) |
|---|---|---|
| 협력자 | 데모 대역 (외부 호출 없음) | `wiring.open_evaluation_deps` — Drive · KorDoc · OpenAI · Langfuse · Salary MCP |
| 정책 | 공개 fixture (`--policy-dir`로 변경) | `JOB_MATCHING_POLICY_DIR` |
| 체크포인트 | `--checkpointer memory`(기본) 또는 `postgres` | `JOB_MATCHING_CHECKPOINTER` (+ `DATABASE_URL`) |
| 카드 | 메모리 | 기본 로컬 폴더(`--cards-dir`), `--publisher notion`은 승인 뒤 |
| 결과 | `synthetic: true` | `synthetic: false` |

> 실제 서버에서 배치를 시작하면 Drive · OpenAI · Langfuse · Salary MCP를 실제로 부른다. 서버를 띄우는 것만으로도 시작 시 Langfuse 프롬프트 조회와 Drive MCP 연결이 일어난다. **사람의 승인 전에는 실제 서버를 띄우거나 호출하지 않는다.** 승인 전 확인은 합성 서버로 한다.

## 1. 실행

```bash
# 합성 (외부 호출 없음)
uv run --locked python -m job_matching.demo.serve
uv run --locked python -m job_matching.demo.serve --print-request > request.json   # POST 본문 예시

# 실제 (승인 뒤). 옵션은 evaluate run과 같다
uv run --locked python -m job_matching.serve --cards-dir <카드 폴더> \
  --io-retries N --llm-retries N --output-fix-attempts N [--backoff-seconds S] \
  [--publisher local|notion] [--api-fallback]
```

- `.env`는 `override=False`로 읽는다. 실제 서버의 설정은 [Evaluation Run Guide](evaluation-run-guide.md) §1과 같다.
- 바인딩: `JOB_MATCHING_API_HOST`(기본 `127.0.0.1`), `JOB_MATCHING_API_PORT`(기본 `8000`). 세 값(`JOB_MATCHING_API_ALLOWED_HOSTS` 포함)은 `shared.config.ApiServerSettings`가 읽고 `.env.example`에 있다. `JOB_MATCHING_DEEP_AGENT_ENABLED=true`이면 CLI와 똑같이 시작 단계(lifespan)에서 멈춘다.
- 설정이 빠지면(정책 폴더, 체크포인트, `DATABASE_URL`, 모델, 재시도 값, 카드 폴더, 비루프백 허용 목록) **아무것도 열기 전에** 빠진 이름을 알리고 exit 1로 멈춘다. Drive · KorDoc · 체크포인트 연결 실패는 lifespan에서 나고 uvicorn이 시작을 멈춘다(exit 1).
- Swagger UI: `http://127.0.0.1:8000/docs`, OpenAPI: `/openapi.json`.
- 프로세스 하나, uvicorn worker 하나로만 띄운다(§4).
- `JOB_MATCHING_CHECKPOINTER=memory`이면 서버가 멈출 때 배치가 모두 사라진다(시작 시 경고). 재개가 필요한 실행은 postgres를 쓴다.

## 2. 엔드포인트

| 메서드 · 경로 | 성공 | 설명 |
|---|---|---|
| `GET /health/live` | 200 | 프로세스 생존 확인 |
| `GET /health/ready` | 200 / 503 | 체크포인트 저장소 응답 여부(`checkpointer: ok/unavailable`)와 `synthetic`. 설정 값·URL·오류 문구는 내보내지 않는다 |
| `POST /api/batches` | 202 | 새 배치를 백그라운드에서 시작. 본문 `{batch_id?, applications: [Application]}`. 응답 `{batch_id, state: running, status_url}`와 `Location` 헤더 |
| `GET /api/batches/{batch_id}` | 200 | 상태(§3)와 현재까지의 `BatchReport` |
| `GET /api/batches/{batch_id}/report` | 200 | 저장된 `BatchReport` v1만 |
| `POST /api/batches/{batch_id}/resume` | 202 / 200 | 체크포인트에서 이어서 실행(`resume_batch`). 이미 끝난 배치는 아무것도 다시 돌리지 않고 200 `state: finished` |

- `applications`의 각 항목은 도메인 `Application`(`id`, `name`, `track`: `신입`·`경력`, `resume_ref`, `portfolio_ref`)이고, id는 배치 안에서 유일해야 한다. `batch_id`는 영문·숫자·`.`·`_`·`-`(100자 이하), 생략하면 `api-<UTC 시각>`으로 만든다.
- **재선별 API는 없다.** 도메인 `select_batch`는 있지만, 저장된 배치에 새 선별 정책을 적용해 체크포인트에 쓰고 카드를 다시 맞추는 유스케이스가 없고 API 형태도 미합의(Architecture Guide §7)라 이번 범위에서 만들지 않았다.
- 발행 재시도(`retry_publishing`)·보상 재조회(`refresh_salary`) 유스케이스는 있으나 이번 API에는 열지 않았다(후속).

### 오류 응답

모든 오류는 `{error, message, fields}` 모양이고 메시지는 고정 문구다. 예외의 원문, 입력 값, 지원자 이름, 토큰, 문서 내용은 응답에 넣지 않는다.

| 상태 | `error` | 언제 |
|---|---|---|
| 422 | `invalid_request` | 본문·경로 검증 실패. `fields`에 위치(`body.applications.0.track`)와 오류 종류만 |
| 400 | `bad_request` | 본문을 읽을 수 없음(예: UTF-8이 아님) |
| 400 | `invalid_host` | 허용하지 않은 Host 헤더(§5) |
| 403 | `origin_not_allowed` | 상태를 바꾸는 요청의 Origin이 서버 자신의 Origin이 아님(§5) |
| 404 | `batch_not_found` | 체크포인트도, 이 프로세스의 실행 기록도 없음 |
| 404 | `not_found` | 없는 경로 |
| 405 | `method_not_allowed` | 경로가 받지 않는 메서드(`Allow` 헤더 유지) |
| 409 | `batch_busy` | 같은 배치에서 실행이 진행 중 (`BatchBusy`) |
| 409 | `server_busy` | 다른 배치가 실행 중 — 서버당 한 번에 한 배치(§3) |
| 409 | `batch_exists` | 이미 체크포인트가 있는 배치 ID로 시작 |
| 409 | `batch_not_started` | 첫 체크포인트를 쓰기 전에 실패한 배치를 재개 — 같은 ID로 다시 시작 |
| 409 | `policies_changed` | 배치 시작 때와 정책 버전이 다름 — 새 배치로 시작 |
| 409 | `batch_conflict` | 그 밖의 `BatchError` |
| 503 | `not_configured` | 설정·정책·프롬프트 오류 |
| 500 | `internal_error` | 예상하지 못한 오류. 서버 로그에는 메서드와 예외 타입 이름만 남고 메시지·traceback은 남지 않는다 |

`BatchReport`에는 HR 화면용으로 지원자 이름과 카드 본문(근거 인용)이 들어 있다. 응답을 저장하거나 공유 저장소에 올리지 않는다.

## 3. 실행 · 상태 모델

- 긴 평가는 요청 안에서 돌리지 않는다. `POST`는 검사와 실행 등록만 하고 202로 바로 돌아가며, 실행은 서버 이벤트 루프의 asyncio 백그라운드 작업이 기존 `start_batch` / `resume_batch`를 그대로 부른다.
- 상태는 두 곳에서 읽는다.
  - 체크포인트(`application/use_cases/batch_status.inspect_batch`): `BatchReport`, 남은 그래프 단계(`pending`), 정책 버전 일치 여부
  - 이 프로세스의 메모리 실행 기록: `running` · `finished` · `failed` · `cancelled`, 시작·종료 시각, 실패한 경우 예외 **타입 이름만**(`error_type`)
- `state` 결정 규칙

  | `state` | 조건 | 할 일 |
  |---|---|---|
  | `running` | 이 프로세스에서 실행 중 | 기다린다 |
  | `finished` | 체크포인트의 남은 단계가 없음 | `report`가 최종 결과 |
  | `failed` | 마지막 실행이 오류·취소로 끝났고 끝나지 않음 | `checkpoint.exists`가 true면 원인 확인 후 `resume`, false면(첫 체크포인트 전 실패) 같은 ID로 다시 `POST /api/batches` |
  | `interrupted` | 남은 단계가 있는데 실행 기록이 없음(재시작 뒤 등) | `resume` |

- 같은 배치에는 한 번에 하나의 실행만 돈다. API가 등록 단계에서 확인하고(확인과 등록 사이에 await가 없다) 유스케이스도 자체 `BatchBusy` 검사를 한다. 동시에 들어온 두 번째 시작·재개는 409 `batch_busy`다. 체크포인트를 읽는 사이에 같은 배치의 다른 실행이 시작·종료됐다면 그 확인은 낡은 것이므로 역시 409 `batch_busy`로 거절하고, 앞선 실행 기록을 덮어쓰지 않는다.
- 상태 조회 중에 실행이 끝나면 체크포인트를 한 번 더 읽는다. 실행이 끝난 직후에 `interrupted`가 잠깐 보이지 않는다.
- **서버당 한 번에 한 배치(MVP).** 다른 배치가 실행 중이면 새 시작·재개는 409 `server_busy`다. 이미 끝난 배치의 재개(200)와 조회는 그대로 된다. 배치 안의 지원자 병렬 처리는 그래프 설정 그대로이고, CLI와 평가 정책에는 영향이 없다. 비용·rate limit을 CLI 한 번 실행과 같은 수준으로 묶기 위한 제한이다.
- 백그라운드 실행이 실패하면 기록은 `failed`와 예외 타입 이름만 남기고, 로그에도 배치 thread ID · 유스케이스 · 타입 이름만 쓴다. 노드 안의 외부 호출 실패는 지금처럼 `SystemIssue`(지원자 `issues`, `batch_issues`)로 결과에 남는다.
- 종료(SIGINT 등) 시 lifespan이 진행 중인 실행을 취소하고 끝날 때까지 기다린 뒤(기록 `cancelled`) 협력자와 체크포인트 풀을 닫는다.
- Windows selector 루프의 KorDoc 스레드 클라이언트는 이미 시작한 파싱을 취소로 멈추지 못한다. 엔진 종료(`aclose`)는 그 파싱이 끝날 때까지 기다린 뒤 워커를 닫고 임시 폴더를 지운다. 그래서 파싱 중에 서버를 멈추면 종료가 최대 `JOB_MATCHING_KORDOC_TIMEOUT_SECONDS`만큼 늦어질 수 있다. 실제 엔진으로 확인한 결과 충돌·임시 폴더 잔존·node 프로세스 잔존은 없었다(`test_api_kordoc.py`).

## 4. 복구 범위와 한계

| 남는 것 | 남지 않는 것 |
|---|---|
| PostgreSQL 체크포인트에 기록된 노드 결과(끝난 지원자, 순위·선별, 질문, 카드 URL) | 중단 시점에 진행 중이던 노드의 작업 — 재개 때 다시 한다(외부 호출도 다시 일어난다) |
| 배치 상태 조회(`GET`)와 `resume` — 재시작 뒤에도 체크포인트에서 동작 | 메모리 실행 기록(`run`, `error_type`) — 재시작 뒤 `run: null`, 상태는 `interrupted` |
| | memory 체크포인트의 모든 것 |

- **자동 재개는 하지 않는다.** 재개는 Drive · 모델 · Salary MCP를 다시 부르는 실제 비용이 드는 일이고, 같은 배치를 다른 프로세스(CLI)가 돌리고 있는지 서버가 알 수 없다. 사람이 상태를 보고 `POST /api/batches/{id}/resume`을 부른다.
- **worker는 하나만.** 실행 기록과 `BatchBusy`는 프로세스 메모리에 있어 여러 worker·프로세스 사이에서는 같은 배치의 동시 실행을 막지 못한다.
- **CLI와 API를 같은 배치에 동시에 쓰지 않는다.** `evaluate resume`(CLI)과 API `resume`이 같은 배치·같은 PostgreSQL을 동시에 쓰면 두 프로세스가 같은 thread에 체크포인트를 섞어 쓴다. 이를 막는 DB 잠금은 없다(Architecture Guide §7 "여러 워커 프로세스에서 같은 thread를 막는 DB 잠금"). 한쪽이 끝난 뒤 다른 쪽을 쓴다.
- 실제 서버는 시작할 때 Drive MCP 세션과 KorDoc 엔진을 열어 서버 수명 동안 유지한다. 오래 띄워 두면 세션·OAuth 토큰이 만료될 수 있으니 실행 때만 띄운다.
- Windows: uvicorn은 CLI와 같은 `shared.aio` 이벤트 루프(selector)로 돈다. psycopg 비동기 모드와 KorDoc 엔진(selector 루프에서는 스레드 클라이언트)이 함께 동작한다.

## 5. 보안

- 기본은 루프백(`127.0.0.1`)에만 바인딩하고, Host 헤더도 `127.0.0.1`·`localhost`·`[::1]`만 정확히 일치로 받는다(DNS rebinding 방지, 그 밖은 400 `invalid_host`). `JOB_MATCHING_API_HOST=::1`이나 `127.0.0.2` 같은 다른 루프백 주소로 바인딩하면 그 주소도 허용 Host에 자동으로 들어간다.
- 루프백이 아닌 주소에 바인딩하려면 `JOB_MATCHING_API_ALLOWED_HOSTS`에 받을 Host 값을 적어야 하고, 없으면 시작하지 않는다(MCP 서버와 같은 규칙). 값은 정확한 이름이어야 하고 와일드카드(`*`)는 시작을 거부한다. IPv6 값은 `::1`처럼 적어도 된다. **API에는 인증이 없으므로** 루프백 밖 노출은 인증을 붙이기 전에는 하지 않는다.
- **CSRF 방어.** 상태를 바꾸는 요청(POST·PUT·PATCH·DELETE)에 `Origin` 헤더가 있으면, 서버 자신의 Origin(허용 Host × `http` × 바인딩 포트, 예: `http://127.0.0.1:8000`) 중 하나와 **정확히** 같아야 한다. 다르거나 `null`이거나 Origin이 둘 이상이면 403 `origin_not_allowed`다. Origin이 없는 클라이언트(curl, 스크립트, CLI)는 그대로 쓸 수 있고, 같은 서버의 Swagger UI도 동작한다. 조회(GET)는 검사하지 않는다(다른 사이트는 응답을 읽을 수 없다).
- 접근 로그는 끈다. 응답·로그에 인증 정보, 입력 값, 예외 원문을 넣지 않는다. 요청 처리 중 예상 못 한 예외는 앱 안에서 고정 500으로 끝나며 uvicorn까지 전파되지 않는다. 이 보장은 **요청 처리에만** 해당한다. 서버 시작·종료(lifespan) 단계의 오류(Drive·KorDoc·체크포인트 연결 실패 등)는 CLI와 마찬가지로 uvicorn이 traceback을 남긴다. 이 시점에는 지원자 데이터가 없고, 어댑터 오류는 고정 문구다(예: PostgreSQL 연결 오류는 접속 정보를 싣지 않는다).
- 이 API는 Jinja2 HR 화면(`presentation/preview.py`)과 아직 연결하지 않았다.

## 6. 테스트

```bash
uv run --locked pytest -q backend/tests/unit/presentation backend/tests/unit/test_serve.py backend/tests/unit/demo/test_demo_serve.py
```

- 기본 테스트는 데모 대역과 memory 체크포인트로 오프라인에서 돈다(시작 → 202 → 상태 → 결과, 404, 409, 검증 오류, 실패 기록, 종료 시 취소, 새 앱에서 재개, Host 제한, Origin 검사, 고정 500과 로그, 400·404·405 형식, 첫 체크포인트 전 실패, 서버당 한 배치, 같은 새 배치의 동시 시작, 응답·로그에 합성 이름·토큰이 없는지).
- PostgreSQL 재시작 시나리오(`test_api_postgres.py`)는 `JOB_MATCHING_TEST_DATABASE_URL`이 있을 때만 돈다. 테스트가 만든 임시 schema에서만 쓰고 끝나면 지운다.
- KorDoc 테스트(서버 루프에서 엔진 시작, 파싱 중 서버 종료 `test_api_kordoc.py`)는 `JOB_MATCHING_TEST_KORDOC_NODE`·`_CLI`가 있을 때만 돈다.
