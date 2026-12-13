# Backend

서비스 코드(`src/job_matching`)와 테스트(`tests/`)를 관리한다.
import 이름은 `job_matching`, 배포 이름은 `ax-job-matching-agent`다.

## 폴더 구성

| 폴더 | 관리 대상 | 상태 |
|---|---|---|
| src/job_matching/domain/ | 공유 상태 스키마와 순수 판단 로직 | 스키마·점수·합의 규칙·순위·선별·보상 밴드 구현 |
| src/job_matching/application/ | 포트, Deep Agent 계약, LangGraph 그래프, 유스케이스 | 포트·계약·정책 검증 유스케이스 구현, 그래프 예정 |
| src/job_matching/infrastructure/ | 외부 서비스 어댑터 | MCP 공통·Drive·Salary MCP·Notion MCP(읽기 전용)·PostgreSQL checkpointer·정책 로더·Langfuse 프롬프트·Null Deep Agent 구현, 나머지 예정 |
| src/job_matching/presentation/ | FastAPI REST, Jinja2 화면 | 예정 |
| src/job_matching/shared/ | 설정, 공통 예외, 진입점용 이벤트 루프 실행 | 구현 |
| src/job_matching/wiring.py | 구현체 조립 | 구현 |
| src/job_matching/mcp_servers.py | 자체 MCP 서버 진입점 | 구현 |
| src/job_matching/checkpoints.py | 체크포인트 테이블 관리 명령 | 구현 |
| tests/ | 오프라인 단위 테스트, 가짜 정책 fixture, 계층 규칙 테스트 | 구현 |

계층 책임과 인터페이스: [Architecture Guide](../guides/architecture-guide.md)

## 개발 원칙

공통 규칙은 [AGENTS.md](../AGENTS.md)를 따른다. 이 폴더에서 특히 지킬 것:

- 계층 의존 방향을 지킨다. `tests/test_architecture.py`가 검사한다.
- 노드 간 데이터 계약은 Pydantic 모델로 정의하고, LLM 출력은 검증 후 다음 단계로 넘긴다.
- 프롬프트 원문과 버전은 Langfuse에서 관리한다. 코드에 프롬프트 문구를 두지 않는다.
- 정책 값은 코드 상수로 두지 않는다. application이 `load_policy`로 읽어 모델로 검증하고, domain 함수는 정책을 인자로 받는다. 정책 모델에는 기본값이 없다.
- 서비스는 합격·불합격을 정하지 않는다. 판정 필드나 합격선 상수를 추가하지 않는다.
- 시스템 원인을 Unknown이나 0점으로 바꾸지 않는다. `SystemIssue`로 남긴다.
- 실제 지원자 개인정보와 인증 정보를 커밋하지 않는다.

## 개발 환경

- Python 3.13 (`.python-version`)
- 의존성·패키지 관리: uv (`pyproject.toml`, `uv.lock`, 빌드 백엔드 `uv_build`)
- 오케스트레이션: LangGraph (Deep Agents는 선택)
- 화면·API: FastAPI + Jinja2 (예정)

```bash
uv sync --locked          # 의존성 + job_matching editable 설치
```

환경 변수는 루트 `.env.example`을 참고한다. 서비스는 `.env`를 자동으로 읽지 않는다. 진입점(`mcp_servers`, `checkpoints` 등)만 `override=False`로 읽는다.
로컬 PostgreSQL은 [Local PostgreSQL Guide](../guides/local-postgres-guide.md)를 따른다.

| 변수 | 용도 |
|---|---|
| `JOB_MATCHING_POLICY_DIR` | Private 정책 파일 폴더 (`internal/` 안, 로컬은 `internal/policy`). 상대경로는 저장소 루트 기준. 없으면 정책이 필요한 실행은 오류 |
| `JOB_MATCHING_DEEP_AGENT_ENABLED` | Deep Agent 근거 탐색 사용 여부 (기본 false) |
| `JOB_MATCHING_PROMPT_LABEL` | Langfuse 프롬프트 label (기본 production) |
| `SALARY_MCP_HOST` · `_PORT` · `_URL` · `_AUTH_TOKEN` · `_ALLOWED_HOSTS` | Salary MCP 바인드(기본 127.0.0.1)·포트, 클라이언트 접속 URL, 전용 Bearer 토큰(32자 이상, 필수), 루프백 밖 바인드 시 허용 Host |
| `NOTION_ENV` | Notion 환경 선택 (`dev` 또는 `prod`). 다른 환경으로 대체하지 않음 |
| `NOTION_{DEV,PROD}_TOKEN` · `NOTION_{DEV,PROD}_DATABASE_ID` | 환경별 Integration Token과 카드 DB ID. Notion MCP 서버만 읽음 |
| `NOTION_MCP_HOST` · `_PORT` · `_URL` · `_AUTH_TOKEN` · `_ALLOWED_HOSTS` | Notion MCP 서버 설정. 토큰은 Salary와 별도이고 Integration Token과 달라야 함 |
| `POSTGRES_USER` · `_PASSWORD` · `_DB` · `_PORT` | 로컬 PostgreSQL 컨테이너 설정 (`compose.yaml`이 읽음) |
| `DATABASE_URL` | 서비스가 쓰는 PostgreSQL 연결 문자열. `POSTGRES_*`와 같은 값이어야 함 |
| `JOB_MATCHING_CHECKPOINTER` | 체크포인트 저장소 `memory` 또는 `postgres`. 필수이며 대체 없음 |
| `JOB_MATCHING_DB_POOL_MIN_SIZE` · `_MAX_SIZE` · `_TIMEOUT_SECONDS` | postgres 연결 풀 크기와 대기 시간 (비우면 1~5개, 10초) |

## 테스트

```bash
uv run --locked pytest                        # backend/tests 전체 (pyproject testpaths)
uv run --locked pytest --cov=job_matching     # 커버리지
```

- 테스트는 오프라인이다. `tests/conftest.py`가 네트워크 연결과 인증 환경변수를 막는다.
- Private submodule 없이 모두 통과해야 한다. 정책이 필요한 테스트는 `tests/fixtures/policy/`의 가짜 값을 쓴다.
- 공개 테스트에는 실제 정책 값과 그 값으로 계산한 숫자(기대 점수 등)를 쓰지 않는다. docstring·주석·테스트 이름도 같다. fixture의 값은 계산 규칙을 보기 위한 가짜 값이다.
- 실제 정책 값이 맞는지는 Private Docs 쪽 검사가 본다. 공개 CI에서는 돌지 않으므로 정책 파일을 고친 사람이 Private 개발 환경에서 돌린다.
- 실제 Google API·OAuth·Notion·LLM·Langfuse를 부르는 테스트는 일반 테스트와 분리하고, 실행 전에 승인을 받는다. Salary·Notion MCP 테스트는 ASGI transport와 가짜 Notion API로 소켓 없이 돈다.
- 체크포인트는 기본 실행에서 메모리 구현으로 저장·실패·재개를 검증한다. 실제 PostgreSQL 테스트는 `JOB_MATCHING_TEST_DATABASE_URL`을 줄 때만 돌고, 테스트마다 임시 스키마를 만들고 지운다. psycopg는 libpq로 직접 접속해 소켓 가드를 거치지 않으므로, 이 변수를 셸에 계속 남겨 두지 않는다.

## 실행

자체 MCP 서버 (Streamable HTTP, `.env`의 해당 변수가 필요하다):

```bash
uv run --locked python -m job_matching.mcp_servers salary   # 보상 참고 MCP
uv run --locked python -m job_matching.mcp_servers notion   # Notion MCP (읽기 전용)
```

설정이나 정책에 문제가 있으면 서버는 listen하기 전에 오류로 멈춘다.

체크포인트 테이블 (`DATABASE_URL`이 필요하다):

```bash
uv run --locked python -m job_matching.checkpoints setup    # 만들기·갱신 (반복 실행 안전)
uv run --locked python -m job_matching.checkpoints check    # 확인만
```
API와 화면은 아직 구현되지 않았다. FastAPI 진입점을 추가하는 PR에서 실행 방법을 적는다.

## 작업 브랜치

권장 접두사: `agent/*` 또는 기능에 맞는 이름 (필수 아님). 커밋 Scope는 `backend`.
