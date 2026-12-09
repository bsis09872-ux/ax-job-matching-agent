# AX Job Matching Agent

AI 기반 직무 적합성 분석 및 지원자 평가 에이전트 프로젝트입니다.

## 프로젝트 소개

기업의 공개 정보, 조직문화, 직무 요구사항과 지원자의 역량을 바탕으로
직무 적합성을 분석하고 근거 기반 평가를 수행하는 시스템을 개발합니다.

초기 조사 대상은 토스의 AI Engineer 및 AX 관련 직무입니다.

## 프로젝트 구조

| 영역                     | 설명                          |
| ------------------------ | ----------------------------- |
| [Lab](lab/README.md)     | 기업 조사, 기획, 설계 및 검증 |
| [Agent](agent/README.md) | 실제 서비스 코드 및 데이터    |
| [Guides](guides/)        | 팀 공통 협업 가이드           |

## 기술 스택

| 구분                    | 기술           |
| ----------------------- | -------------- |
| 실행 환경               | Python 3.13    |
| 패키지 관리             | uv             |
| 에이전트 오케스트레이션 | LangGraph      |
| LLM 프레임워크          | LangChain      |
| 데이터 검증             | Pydantic       |
| 프롬프트 및 관측 관리   | Langfuse       |
| 코드 품질               | Ruff           |
| 테스트                  | Pytest         |
| CI                      | GitHub Actions |
| 모델 및 배포 환경       | TBD            |

## 개발 환경 설정

### 초기 설정

Python 실행 환경과 프로젝트 의존성을 설치합니다.

    uv sync

설치 상태를 확인합니다.

    uv run python --version
    uv tree --depth 1

### 패키지 관리

- 일반 패키지 추가: `uv add <package>`
- 개발용 패키지 추가: `uv add --dev <package>`
- 패키지 제거: `uv remove <package>`
- 의존성 동기화: `uv sync`
- Lock 파일 기준 설치: `uv sync --locked`

공통 의존성 변경은 chore 브랜치에서 진행하며,
pyproject.toml과 uv.lock을 함께 커밋합니다.

### 로컬 코드 검증

PR 생성 전 다음 명령어를 실행합니다.

    uv run ruff check . .github/scripts
    uv run ruff format --check . .github/scripts

자동 수정이 필요한 경우:

    uv run ruff check . .github/scripts --fix
    uv run ruff format . .github/scripts

### 환경변수 관리

필요한 경우 .env.example을 복사하여 .env를 생성합니다.
실제 인증 정보는 Git에 커밋하지 않습니다.

세부 CI 검증 규칙은 [CI Guide](guides/ci-guide.md)를 참고합니다.

## 협업 가이드

프로젝트 참여 전 아래 문서를 확인해 주세요.

- [프로젝트 참여 및 레포 관리](CONTRIBUTING.md)
- [Git Workflow](guides/git-workflow.md)
- [Code Convention](guides/code-convention.md)
- [Commit Convention](guides/commit-convention.md)
- [Langfuse Guide](guides/langfuse-guide.md)
- [CI Guide](guides/ci-guide.md)

## 프로젝트 상태

초기 조사 및 설계 단계

## 팀원

TBD

## 참고 사항

본 프로젝트는 공개자료를 기반으로 설계한 교육용 프로젝트입니다.
실제 기업의 내부 채용 정책이나 공식 평가 결과를 대변하지 않습니다.
