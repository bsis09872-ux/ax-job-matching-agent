# AGENTS.md

사람과 코딩 에이전트(Claude Code, Codex 등)가 이 저장소에서 함께 따르는 작업 규칙의 기준 문서다.
다른 문서와 내용이 다르면 이 문서를 먼저 고치고, 세부 절차는 [guides/](guides/)를 따른다.

## 1. 프로젝트가 지키는 원칙

- 서비스는 **합격·불합격을 결정하지 않는다.** 순위와 근거를 전달하고, 결정은 사람이 한다.
- **점수·순위·선별·발행은 결정론적 Python 로직**이 맡는다. LLM과 Deep Agent는 정보 추출, 근거 확인, 평가, 질문 생성에만 쓴다.
- **Unknown에 임의의 점수를 넣지 않는다.** 시스템 오류는 Unknown이나 0점으로 바꾸지 않고 재처리 또는 사람 확인으로 보낸다.
- 모든 판단은 지원서 원문 구절(근거 ID)까지 추적할 수 있어야 한다.
- 평가 정책의 구체적인 값(가중치, 임계값, 밴드, 루브릭 문구)과 운영 프롬프트는 **공개 저장소에 쓰지 않는다.**
  정책 값은 Private Docs submodule(`internal/`)에서, 프롬프트는 Langfuse에서 읽는다.
- 정해지지 않은 정책이나 스키마를 코드로 임의로 확정하지 않는다. 확인이 필요하면 멈추고 묻는다.

## 2. 저장소 구조

```text
backend/
  src/job_matching/      Python 패키지 (import 이름: job_matching)
    domain/              Domain: 순수 모델과 함수 (state.py, 점수·합의·순위·선별·보상 밴드)
    application/         ports.py, deep_agent.py, graph/(예정), use_cases/(예정)
    infrastructure/      drive/, private/, langfuse/, deep_agents/, …
    presentation/        FastAPI + Jinja2                              (예정)
    shared/              설정(config.py), 공통 예외(errors.py)
    wiring.py            포트에 구현체를 조립하는 유일한 모듈
  tests/                 conftest.py(오프라인 가드), unit/, fixtures/, test_architecture.py
internal/                Private Docs submodule (gitlink만 추적)
lab/                     공개 가능한 조사·설계 자료
guides/                  협업·개발 가이드
```

계층 책임, 구현 완료·예정 목록, 인터페이스는 [Architecture Guide](guides/architecture-guide.md)에 있다.

## 3. 계층 규칙

의존 방향: `presentation → application → domain`, `infrastructure → application.ports, domain`, `wiring → 전부`.

| 계층 | 하지 않는 것 |
|---|---|
| domain | langgraph, langchain, MCP, Google, httpx, FastAPI, Langfuse, deepagents import. 파일·네트워크·LLM 접근. 다른 계층 import |
| application | infrastructure, presentation, wiring import. 외부 SDK 직접 사용 (포트로만) |
| infrastructure | application의 graph·use_cases, presentation, wiring import |
| presentation | infrastructure 직접 import |
| shared | 비즈니스 로직, 다른 계층 import |

`backend/tests/test_architecture.py`가 이 규칙을 검사한다. 규칙을 바꾸려면 테스트와 이 표를 함께 고친다.

## 4. Public / Private 경계

- `internal/`은 Private Docs 저장소의 **유일한 공식 연결 경로**다. 공개 저장소에는 `.gitmodules`와 gitlink만 기록된다.
- `internal/` 안의 파일을 공개 저장소에 복사·커밋하지 않는다. Private 저장소 자체도 이 저장소 작업에서 수정·push하지 않는다.
- 런타임은 `JOB_MATCHING_POLICY_DIR`가 가리키는 정책 파일만 읽는다. LLM이나 Deep Agent 도구에 `internal/` 경로를 넘기지 않는다.
- 정책이 필요한 실행에서 정책 폴더가 없으면 기본값으로 대체하지 않고 오류를 낸다.
- 공개 테스트는 `backend/tests/fixtures/`의 가짜 값만 쓴다.
- 인증 정보(`secrets/`, `.env`), 지원자 개인정보, 로컬 실험 산출물은 어느 저장소에도 커밋하지 않는다.

자세한 절차: [Submodule Guide](guides/submodule-guide.md)

## 5. 개발 명령

```bash
uv sync --locked                                   # 의존성과 패키지(editable) 설치
uv run --locked pytest                             # 전체 오프라인 테스트
uv run --locked pytest --cov=job_matching          # 커버리지
uv run --locked ruff check . .github/scripts
uv run --locked ruff format --check . .github/scripts
uv lock --check
```

- 테스트는 네트워크를 쓰지 않는다. `backend/tests/conftest.py`가 소켓 연결과 인증 환경변수를 막는다.
- 실제 Google API, OAuth, 운영 LLM, Langfuse 호출은 사람의 명시적 승인 없이 실행하지 않는다.
- 새 의존성은 목적을 공유한 뒤 추가하고, 기존 패키지 버전은 이유 없이 올리지 않는다.

## 6. Git 작업

- `main`이 유일한 장기 브랜치다. 직접 push하지 않고 PR로 반영한다. force push와 공개 이력 재작성은 하지 않는다.
- 커밋 형식은 [Commit Convention](guides/commit-convention.md)을 따른다. 서비스 코드의 Scope는 `backend`다.
- PR은 `Repository Policy`, `Code Quality` 검사를 통과해야 한다.
- 다른 팀원의 브랜치는 임의로 삭제하지 않는다.

## 7. 관련 문서

- [CONTRIBUTING.md](CONTRIBUTING.md) — 협업 원칙과 저장소 구조
- [Architecture Guide](guides/architecture-guide.md) — 계층, 인터페이스, 병렬 개발 영역
- [Submodule Guide](guides/submodule-guide.md) — Private Docs 연결
- [Code Convention](guides/code-convention.md), [Git Workflow](guides/git-workflow.md), [CI Guide](guides/ci-guide.md), [Langfuse Guide](guides/langfuse-guide.md)
