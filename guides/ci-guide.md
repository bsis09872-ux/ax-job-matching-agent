# CI Guide

## 1. 목적

GitHub Actions를 활용하여 협업 규칙, 코드 품질 및 보안을
자동으로 검증합니다.

CI는 코드의 정상 작동과 일관성을 검증하기 위한 것이며,
자동 배포(CD)는 현재 적용하지 않습니다.

## 2. Workflow 구성

| Workflow          | 역할                                 |
| ----------------- | ------------------------------------ |
| Repository Policy | PR 대상 및 비공개 파일 검증           |
| Code Quality      | 코드 품질, 테스트, 의존성, 보안 검증 |

## 3. Repository Policy

### PR 대상 및 비공개 파일

- 모든 작업 브랜치는 최신 main에서 분기합니다.
- Pull Request의 대상 브랜치는 main입니다.
- 브랜치 이름과 브랜치별 변경 가능 폴더는 제한하지 않습니다.
- 변경 파일에 private-docs/ 또는 secrets/ 경로, .env, .env.*
  (.env.example 제외), .pem 또는 .key 파일이 있으면 실패합니다.
- 변경 파일에 internal/ 아래 경로가 있거나, internal이 gitlink가 아니면 실패합니다.
- 파일 이동 및 삭제도 비공개 파일 검사에 포함됩니다.

## 4. Code Quality

| 검사          | 도구       | 목적                            |
| ------------- | ---------- | ------------------------------- |
| Lint          | Ruff       | 코드 스타일 및 잠재적 오류 검사 |
| Format        | Ruff       | 코드 형식 통일                  |
| Dependency    | uv         | 의존성 및 Lock 파일 검증        |
| Test          | Pytest     | 서비스 코드 검증                |
| Workflow      | Actionlint | GitHub Actions 문법 검사        |
| Security      | Gitleaks   | 비밀정보 검출                   |
| Private Files | Git        | 비공개 폴더 추적 및 submodule 경계 검사 |

Private Files 검사는 다음을 확인합니다.

- private-docs/ 아래 파일이 추적되지 않는지 (방어용)
- internal이 정확히 하나의 gitlink(mode 160000)인지
- .gitmodules에 internal submodule 하나만 허용된 URL로 있는지

Code Quality는 submodule을 받지 않습니다(`submodules: false`).
Private 저장소 자격증명 없이 모든 공개 테스트가 통과해야 합니다.

현재 Python 3.13을 잠정 기준으로 사용합니다.

### Deep Agents extra (선택 검사)

같은 workflow의 별도 job입니다. 필수 검사가 아니며 Code Quality job은 그대로입니다.

- `uv sync --locked --extra deep-agents`로 선택 의존성까지 설치한 뒤 Deep Agent 테스트만 실행합니다.
- `uv run --locked --no-sync`를 씁니다. `--no-sync` 없이 실행하면 다시 동기화하면서 extra가 빠집니다.
- `uv.lock`은 이미 extra까지 해석되어 있어 lock을 바꾸지 않습니다. API 키를 쓰지 않고 스크립트 모델만 씁니다.
- 안정되면 팀 합의 뒤 Required Status Checks에 추가할 수 있습니다.

## 5. 자동 실행 조건

| 이벤트                  | Repository Policy | Code Quality |
| ----------------------- | ----------------- | ------------ |
| PR 생성                 | O                 | O            |
| PR에 추가 Push          | O                 | O            |
| PR 본문 수정            | O                 | X            |
| PR 재오픈               | O                 | O            |
| Draft PR 검토 준비 완료 | O                 | O            |
| main 반영               | X                 | O            |
| 수동 실행               | X                 | O            |

## 6. 로컬 코드 검증

Python 및 uv가 설치된 환경에서 실행합니다.

### Lint 검사

```bash
uv run ruff check . .github/scripts
```

### Lint 자동 수정

```bash
uv run ruff check . .github/scripts --fix
```

### Format 검사

```bash
uv run ruff format --check . .github/scripts
```

### Format 적용

```bash
uv run ruff format . .github/scripts
```

자동 수정 후에는 변경 내용을 확인합니다.

### 의존성 검사

pyproject.toml과 uv.lock이 구성된 이후 사용합니다.

```bash
uv lock --check
uv sync --locked
```

### 테스트

pyproject.toml의 testpaths(backend/tests)를 사용합니다.

```bash
uv run --locked pytest -q
uv run --locked pytest -q --cov=job_matching --cov-report=term
```

계층 import 규칙(backend/tests/test_architecture.py)도 이 테스트에 포함됩니다.

## 7. CI 실패 시 해결 방법

| 오류                  | 해결 방법                          |
| --------------------- | ---------------------------------- |
| Ruff lint failure     | Lint 오류 수정                     |
| Ruff format failure   | Ruff Format 적용                   |
| Dependency failure    | pyproject.toml 및 uv.lock 확인     |
| Test failure          | 실패한 테스트 및 코드 수정         |
| Actionlint failure    | Workflow YAML 문법 수정            |
| Private file detected | Git 추적 대상에서 제외             |
| Secret detected       | 노출된 인증 정보 폐기 및 이력 확인 |

CI 실패 시 GitHub PR의 Checks 탭에서 실행 로그를 확인합니다.

오류를 수정하고 동일한 작업 브랜치에 Push하면
CI가 다시 실행됩니다.

## 8. 보안 원칙

- API Key 및 실제 지원자 개인정보를 커밋하지 않습니다.
- Private 자료는 internal/ submodule로만 연결하고 내용을 커밋하지 않습니다.
- private-docs/는 방어용으로 계속 Git 추적 대상에서 제외합니다.
- CI에 불필요한 쓰기 권한을 부여하지 않습니다.
- 일반 CI에서 실제 LLM API를 호출하지 않습니다.
- LLM 관련 단위 테스트에는 Mock 사용을 권장합니다.
- 노출된 인증 정보는 파일 삭제만으로 해결되지 않습니다.

## 9. Merge 조건

Required Status Checks 연동 완료 후에는 다음 검사를
모두 통과해야 main으로 병합할 수 있습니다.

- Repository Policy
- Code Quality

CI는 자동으로 코드를 수정하거나 Merge하지 않습니다.

## 10. 향후 확장

서비스 구현에 따라 다음 검증을 추가할 수 있습니다.

- Pydantic 스키마 검증
- LangGraph 노드 및 워크플로 테스트
- FastAPI API 테스트
- PostgreSQL 통합 테스트
- Langfuse 기반 평가
- LLM 평가 회귀 테스트
- 자동 배포(CD)

LLM을 실제로 호출하는 평가는 비용 및 실행 시간을 고려하여
일반 CI와 분리하는 것을 원칙으로 합니다.

## 관련 문서

- [Git Workflow](git-workflow.md)
- [Code Convention](code-convention.md)
- [Commit Convention](commit-convention.md)
- [Langfuse Guide](langfuse-guide.md)
- [Submodule Guide](submodule-guide.md)
- [Repository & Collaboration Guide](../CONTRIBUTING.md)
