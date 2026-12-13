# Local PostgreSQL Guide

LangGraph 실행 상태(체크포인트)를 저장할 로컬 PostgreSQL을 Docker Compose로 띄우고 연결하는 절차다.
모든 팀원이 같은 이미지·포트·이름을 쓰므로, 아래 순서대로 하면 같은 환경이 만들어진다.
현재 범위는 로컬 실행 환경뿐이다. 클라우드 DB는 아직 쓰지 않는다.

| 항목 | 값 |
|---|---|
| 이미지 | `postgres:17.12` (고정) |
| 컨테이너 | `ax-job-matching-postgres` |
| 포트 | `127.0.0.1:5435` → 컨테이너 `5432` (이 PC에서만 접속) |
| DB / 사용자 | `job_matching` / `job_matching` |
| Volume | `ax-job-matching-pgdata` (처음 `up`할 때 Compose가 만든다) |

## 1. 준비물

- Docker Desktop (Compose v2, `docker compose version`으로 확인)
- `uv` (`uv sync --locked`까지 마친 상태)

## 2. `.env` 채우기

`.env`는 저장소 루트에 두며 커밋하지 않는다. Compose와 애플리케이션이 같은 파일을 읽는다.

```dotenv
POSTGRES_USER=job_matching
POSTGRES_PASSWORD=<직접 생성한 비밀번호>
POSTGRES_DB=job_matching
POSTGRES_PORT=5435
DATABASE_URL=postgresql://job_matching:<같은 비밀번호>@127.0.0.1:5435/job_matching

# 체크포인트 저장소: memory 또는 postgres. 비워 두면 실행이 멈춘다(자동 대체 없음)
JOB_MATCHING_CHECKPOINTER=postgres
```

- 비밀번호는 각자 만든다: `uv run python -c "import secrets; print(secrets.token_urlsafe(32))"`
  이 방식은 URL에 그대로 넣어도 되는 문자만 만든다. 다른 문자를 쓰면 `DATABASE_URL`에서는 퍼센트 인코딩해야 한다.
- `DATABASE_URL`의 사용자·비밀번호·포트·DB 이름은 위 `POSTGRES_*` 값과 같아야 한다.
- `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`가 비어 있으면 Compose가 시작을 거부한다.
- 비밀번호를 메신저, 문서, 이슈, 커밋에 남기지 않는다. 팀원끼리 공유할 필요도 없다(각자 로컬 DB).
- 연결 풀 크기와 대기 시간은 기본값(1~5개, 10초)으로 충분하다.
  바꿀 때만 `JOB_MATCHING_DB_POOL_MIN_SIZE`, `JOB_MATCHING_DB_POOL_MAX_SIZE`, `JOB_MATCHING_DB_POOL_TIMEOUT_SECONDS`를 쓴다.

## 3. DB 띄우기

```bash
docker compose up -d postgres
docker compose ps          # STATUS가 healthy가 될 때까지 기다린다
```

## 4. 체크포인트 테이블 만들기

애플리케이션은 시작할 때 테이블을 만들지 않는다. DB마다 한 번, 그리고 `langgraph-checkpoint-postgres`를 올린 뒤에 실행한다.

```bash
uv run python -m job_matching.checkpoints setup   # 만들기 또는 갱신 (여러 번 실행해도 안전)
uv run python -m job_matching.checkpoints check   # 바꾸지 않고 상태만 확인
```

`checkpoint tables: v9 of v9 (current)`처럼 나오면 된다(숫자는 라이브러리 버전에 따라 다르다).
테이블이 없거나 오래되면 `check`와 애플리케이션 시작이 모두 실패하고 `setup`을 안내한다.

## 5. 접속 확인 (필요할 때)

비밀번호를 화면에 띄우지 않고 확인한다.

```bash
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select version();"'
```

## 6. 평소 사용

| 하려는 일 | 명령 |
|---|---|
| 시작 | `docker compose up -d postgres` |
| 멈춤 (데이터 유지) | `docker compose stop postgres` |
| 컨테이너 제거 (데이터 유지) | `docker compose down` |
| 로그 | `docker compose logs -f postgres` |

- 데이터는 Volume `ax-job-matching-pgdata`에 남는다. `docker compose down -v`나 `docker volume rm`은 데이터를 지우므로 쓰지 않는다.
- `docker compose config`는 비밀번호를 그대로 출력한다. 설정 확인은 `docker compose config --quiet`(문법 검사만)로 한다.

## 7. 자주 겪는 문제

- **5435 포트를 이미 쓰고 있다**: `.env`의 `POSTGRES_PORT`와 `DATABASE_URL`의 포트를 함께 바꾼다.
- **`.env`의 비밀번호를 바꿨는데 접속이 안 된다**: `POSTGRES_PASSWORD`는 Volume이 비어 있을 때(최초 초기화)만 적용된다.
  이미 초기화된 DB는 컨테이너 안에서 바꾼다.
  `docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\password"'`
- **`volume ... already exists but was not created by Docker Compose` 경고**: Volume을 직접 만든 PC에서만 나온다. 기존 데이터를 그대로 쓰므로 무시해도 된다.
- **`JOB_MATCHING_CHECKPOINTER must be 'memory' or 'postgres'`**: 2절의 값을 넣는다. `memory`는 프로세스가 끝나면 상태가 모두 사라진다.
- **Windows에서 `Selector event loop` 오류**: psycopg 비동기 모드는 Windows 기본 이벤트 루프(Proactor)를 지원하지 않는다.
  직접 진입점을 만들 때는 `asyncio.run` 대신 `job_matching.shared.aio.run`을 쓴다. Linux에는 해당하지 않는다.

## 8. 테스트

- 기본 테스트(`uv run --locked pytest`)는 DB를 쓰지 않는다. 체크포인트는 메모리 구현으로 저장·실패·재개를 검증한다.
- 실제 PostgreSQL 테스트는 `JOB_MATCHING_TEST_DATABASE_URL`을 설정했을 때만 돈다.
  테스트마다 임시 스키마를 만들고 끝나면 지우므로 로컬 데이터에 남는 것이 없다.

  ```bash
  # bash. 값은 DATABASE_URL과 같게 두면 된다
  JOB_MATCHING_TEST_DATABASE_URL="$(grep '^DATABASE_URL=' .env | cut -d= -f2-)" uv run --locked pytest backend/tests/unit/infrastructure/checkpoint
  ```

  이 변수를 셸에 계속 남겨 두지 않는다(export 금지). 남아 있으면 기본 테스트 실행도 DB에 접속한다.
