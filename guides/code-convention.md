# Code Convention

Python 기반 프로젝트의 초기 코드 작성 가이드입니다.

세부 도구 설정은 개발 환경 확정 후 적용합니다.

## 1. 기본 규칙

- PEP 8을 기준으로 작성합니다.
- 들여쓰기는 공백 4칸을 사용합니다.
- 최대 줄 길이는 88자를 권장합니다.
- Ruff를 Linter 및 Formatter로 사용합니다.
- 함수의 입력과 반환값에 타입 힌트를 작성합니다.
- 주요 공개 함수 및 클래스에 Docstring을 작성합니다.

## 2. 네이밍

| 대상 | 규칙 | 예시 |
|---|---|---|
| 변수 | snake_case | candidate_data |
| 함수 | snake_case | extract_candidate |
| 클래스 | PascalCase | CandidateProfile |
| Pydantic 모델 | PascalCase | EvaluationResult |
| 상수 | UPPER_SNAKE_CASE | DEFAULT_MODEL |
| Python 파일 | snake_case | screening_node.py |
| 문서 파일 | kebab-case. 예외는 8절 | evaluation-guide.md |

파일과 폴더 이름의 세부 규칙은 8절을 따릅니다.
클래스 CandidateProfile의 모듈 파일 이름은 candidate_profile.py입니다.

## 3. 모듈 설계

- 하나의 함수와 모듈에 과도한 책임을 부여하지 않습니다.
- 중복 코드는 공통 모듈로 분리합니다.
- 불필요한 의존성 및 순환 참조를 피합니다.
- 설정값과 모델명을 하드코딩하지 않습니다.
- 구체적인 예외를 처리하고 오류를 숨기지 않습니다.
- 서비스 로그에는 민감정보를 포함하지 않습니다.

## 4. Agent 및 LLM 코드

- 각 평가 노드의 책임을 명확하게 정의합니다.
- 노드 간 입력과 출력 계약을 명시합니다.
- Pydantic 모델을 활용하여 구조화된 데이터를 검증합니다.
- 정보가 없는 경우 임의로 생성하지 않습니다.
- 평가 결과와 판단 근거를 구분합니다.
- 프롬프트와 실행 로직을 분리합니다.
- 프롬프트는 Langfuse에서 버전 관리합니다.
- 개별 노드를 독립적으로 테스트할 수 있도록 구성합니다.

## 5. 평가 관련 원칙

- 공개된 기업 정보와 팀이 설계한 평가 기준을 구분합니다.
- 근거가 없는 평가를 지양합니다.
- 직무와 무관한 개인정보를 평가 기준으로 사용하지 않습니다.
- 평가 결과의 한계와 불확실성을 기록합니다.

## 6. 테스트 및 코드 품질

예정 도구:

- Ruff check
- Ruff format --check
- Pytest

테스트 파일 이름은 8절을 따릅니다.
위치는 backend/tests/이고, 기본 형식은 test_*.py입니다.
단위 테스트는 backend/tests/unit/ 아래에 소스와 같은 계층 경로로 둡니다.

자동화 도입 전에도 변경 코드의 정상 작동을 직접 확인합니다.

## 7. 의존성

새로운 외부 라이브러리를 도입하는 경우
도입 목적과 필요성을 팀원에게 공유합니다.

## 8. 파일과 폴더 이름

2절의 Python 파일 snake_case, 문서 파일 kebab-case를
유형별로 나눈 규칙입니다.

이름을 바꾸는 커밋은
[Commit Convention](commit-convention.md) 6절을 따릅니다.

파일명 패턴은 아직 CI에서 검사하지 않습니다.
check_policy.py는 PR 대상이 main인지와 변경 파일의 비공개 파일 여부를 검사합니다.
파일명 자동 검사는 후속 작업으로 추가할 수 있습니다.

### 공통

- 파일명과 폴더명의 기본 문자는 영문 소문자, 숫자, 하이픈(-), 밑줄(_), 점(.)입니다.
- 공백, 한글, 괄호, 그 밖의 특수문자는 사용하지 않습니다.
- 확장자는 소문자입니다.
- 대문자는 아래 "도구가 정한 이름"에만 사용합니다.
- 날짜가 들어가면 ISO 8601의 YYYY-MM-DD를 사용합니다.
- 밑줄은 Python 모듈, 패키지, 테스트, 스크립트에 사용합니다.
- 하이픈은 문서, 데이터, Workflow, 프롬프트 이름에 사용합니다.
- 배포 버전은 pyproject.toml의 version에 둡니다.
- import하는 Python 모듈 이름에는 버전을 넣지 않습니다.
- 프롬프트 버전은 Langfuse label로 관리합니다.

### 유형별 규칙

| 대상 | 규칙 | 좋은 예 | 나쁜 예 |
|---|---|---|---|
| Python 모듈 | snake_case, .py | screening_node.py | ScreeningNode.py |
| Python 패키지 폴더 | 소문자, 하이픈 금지 | job_matching | job-matching |
| 배포 이름 | pyproject.toml name, 하이픈 허용 | ax-job-matching-agent | Ax_Job_Matching |
| 테스트 | backend/tests/**/test_*.py | test_screening_node.py | test-screening.py |
| 문서 | kebab-case, .md | evaluation-criteria.md | 평가 기준.md |
| 날짜 문서 | YYYY-MM-DD-topic.md | 2026-12-09-meeting.md | 09-12-2026-meeting.md |
| guides | kebab-case와 역할 접미사 | ci-guide.md | ci_guide.md |
| 조사 자료 | lab/ 아래 kebab-case | toss-ai-engineer-jd.md | Toss JD.md |
| 테스트 fixture | backend/tests/fixtures/ 아래 kebab-case | sample-policy.yaml | Sample Policy.YAML |
| 프롬프트 | Langfuse kebab-case | screening-evaluation | screening_evaluation |
| Workflow | kebab-case, .yml | repository-policy.yml | repository_policy.yaml |
| 스크립트 | snake_case, .py | check_policy.py | check-policy.py |
| 환경변수 예시 | 커밋은 .env.example만 | .env.example | .env.local |

- Python 모듈과 패키지에 하이픈을 넣으면 import할 수 없습니다.
  PEP 8은 모듈 이름을 소문자로 두고, 필요하면 밑줄을 씁니다.
  패키지 이름의 밑줄은 권장하지 않으나,
  단어 구분에는 snake_case를 사용할 수 있습니다.
- 배포 이름 ax-job-matching-agent와 import 패키지 이름은 따로 둡니다.
  패키지 폴더는 Python 식별자여야 합니다. 예: ax_job_matching.
- backend/src/, backend/tests/는 역할 폴더입니다.
  패키지 이름이 아닙니다. import 패키지는 job_matching입니다.
- 테스트도 Python 모듈입니다. 기본 이름은 test_<대상>.py입니다.
  Code Quality workflow는 pyproject.toml의 testpaths(backend/tests)에서
  test_*.py를 실행합니다.
  새 테스트는 test_*.py로 작성합니다.
- guides 접미사는 역할을 나눕니다.
  convention은 작성 규칙, guide는 사용 방법, workflow는 절차입니다.
- 회의록 파일명은 [Lab README](../lab/README.md)와 같이
  YYYY-MM-DD-topic.md입니다.
- 프롬프트 원문은 Langfuse를 기준으로 합니다.
  Git에 실행용 프롬프트 원문을 중복으로 두지 않습니다.
  예외적으로 파일을 둘 때는 Langfuse와 같은 kebab-case에
  소문자 확장자를 붙입니다. 예: screening-evaluation.md.
- 데이터와 문서 파일명에 _v2, -final, -final2를 붙여
  버전을 나타내지 않습니다.
  날짜가 필요한 스냅샷만 YYYY-MM-DD 접두사를 사용합니다.
- 내보낸 결과물처럼 버전을 이름에 남겨야 하면
  끝에 -v1 또는 -v1.2.0을 붙입니다.
  import하는 Python 모듈에는 적용하지 않습니다.
- pdf, png처럼 첨부 파일도 이름 규칙은 같고
  확장자만 해당 형식의 소문자를 사용합니다.

피해야 할 추가 예:

- screening node.py (공백)
- schema_v2.py (모듈 이름에 버전)
- notes-final-final.md (버전 대신 수식어)
- CandidateProfile.py (클래스 이름을 파일명에 그대로 사용)

### 폴더

| 대상 | 규칙 | 좋은 예 | 나쁜 예 |
|---|---|---|---|
| 영역 폴더 | 소문자 한 단어 | lab, agent, guides | Lab, my guides |
| 문서·데이터 폴더 | 소문자. 여러 단어면 kebab-case | lab/research | lab/Research Notes |
| Python 패키지 폴더 | snake_case | backend/src/job_matching | backend/src/job-matching |
| GitHub 메타 폴더 | 도구 고정 이름 | .github/workflows | .github/Workflows |

현재 폴더 이름은 이 규칙을 따릅니다.

lab/docs, lab/research, backend/src, backend/tests,
.github/workflows, .github/scripts, guides, internal.

빈 디렉터리를 유지할 때는 .gitkeep을 사용합니다.

공개하지 않는 자료는 Private Docs 저장소에 두고 internal/ submodule로만 연결합니다.
예전 로컬 폴더 이름인 private-docs는 방어용으로 계속 Git 추적에서 제외합니다.

브랜치 이름에 따른 변경 가능 폴더 제한은 없습니다.
새 최상위 폴더 등 공통 구조 변경은 팀원과 협의합니다.

### 도구가 정한 이름

다음 이름은 도구 또는 이 저장소의 고정 이름입니다.
kebab-case나 snake_case로 바꾸지 않습니다.

| 파일 | 근거 |
|---|---|
| README.md | GitHub가 디렉터리 설명으로 표시. 루트, lab, agent |
| CONTRIBUTING.md | GitHub 커뮤니티 문서 |
| AGENTS.md | 코딩 에이전트 공통 작업 규칙 (Codex 등이 읽는 이름) |
| CLAUDE.md | Claude Code가 읽는 이름. AGENTS.md를 참조만 함 |
| .gitmodules | Git submodule 설정 |
| LICENSE | 라이선스 파일. 현재 저장소에는 없음 |
| .github/pull_request_template.md | GitHub PR 템플릿 고정 이름 |
| pyproject.toml | PEP 621 프로젝트 메타데이터 |
| uv.lock | uv lock 파일 |
| ruff.toml | Ruff 설정 |
| .python-version | uv, pyenv가 읽는 버전 파일 |
| .gitignore | Git 무시 규칙 |
| .gitattributes | Git 속성 |
| .env.example | 커밋하는 환경변수 예시 |
| .gitkeep | 빈 디렉터리 유지 관례. Git 전용 이름은 아님 |

.env, .env.local, .env.production처럼 값이 들어 있는 파일은 커밋하지 않습니다.
.gitignore는 .env.*를 무시하고 .env.example만 다시 포함합니다.
check_policy.py도 .env.example 외의 환경변수 파일을 거부합니다.

루트 파일에도 브랜치별 허용 목록을 적용하지 않습니다.
CHANGELOG.md 등 공통 파일은 필요에 따라 팀원과 협의하여 추가합니다.

JavaScript와 TypeScript 파일은 이 저장소에 두지 않습니다.
Airbnb React/JSX 스타일의 컴포넌트 파일명 PascalCase
(CandidateCard.tsx)와 테스트 파일 *.test.ts, *.spec.ts는
Python 모듈 규칙에 포함하지 않습니다.

### 현재 규칙을 따르지 않는 파일

2026-12-10에 git ls-files로 확인한 추적 파일 26개를
이 절의 규칙과 대조했습니다.

> 아래 목록은 2026-12-10 시점의 점검 기록입니다. 2026-12-12 구조 개편으로
> agent/ 폴더는 backend/로 바뀌었고 .gitkeep 파일은 제거되었습니다.
> 현재 구조는 [Architecture Guide](architecture-guide.md)를 참고합니다.

규칙을 위반하는 파일명은 없습니다.

일반 kebab-case, snake_case와 철자가 다르지만
고정 이름으로 유지하는 파일은 다음과 같습니다.
README, CONTRIBUTING, PR 템플릿, 설정 파일의 이름을 바꾸면
GitHub 또는 해당 도구가 인식하지 못합니다.
.gitkeep은 빈 디렉터리를 유지하는 이 저장소의 관례입니다.

- README.md, lab/README.md, agent/README.md
- CONTRIBUTING.md
- .github/pull_request_template.md
- pyproject.toml, uv.lock, ruff.toml, .python-version
- .gitignore, .gitattributes, .env.example
- lab/docs/.gitkeep, lab/research/.gitkeep
- agent/src/.gitkeep, agent/data/.gitkeep, agent/tests/.gitkeep

규칙을 만족하는 그 밖의 파일:

- .github/scripts/check_policy.py, check_pr.py
- .github/workflows/ci.yml, repository-policy.yml
- guides/ci-guide.md, code-convention.md, commit-convention.md
- guides/git-workflow.md, langfuse-guide.md

아직 저장소에 없어 이름을 검사하지 못한 대상:

- agent/tests/test_*.py
- lab/docs/의 YYYY-MM-DD-topic.md
- agent/data/의 kebab-case 데이터 파일
- Langfuse의 kebab-case 프롬프트 이름

### 참고

- PEP 8 Package and Module Names: https://peps.python.org/pep-0008/#package-and-module-names
- PEP 621 pyproject.toml: https://peps.python.org/pep-0621/
- pytest python_files 기본값 test_*.py, *_test.py: https://docs.pytest.org/en/stable/reference/reference.html#confval-python_files
- ISO 8601 달력 날짜: YYYY-MM-DD
- GitHub README, CONTRIBUTING, Pull Request template 파일명
- Airbnb React/JSX Style Guide의 PascalCase 컴포넌트 파일명. 이 저장소의 Python 규칙에는 포함하지 않습니다.
- Langfuse Guide의 프롬프트 kebab-case
- 이 저장소 check_policy.py, .github/workflows/ci.yml, .gitignore
