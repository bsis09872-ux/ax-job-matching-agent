# Repository & Collaboration Guide

## 1. 기본 협업 원칙

- 모든 작업은 최신 main 브랜치를 기준으로 시작합니다.
- dev 브랜치는 사용하지 않습니다.
- main에 직접 Push하지 않습니다.
- main 반영은 반드시 Pull Request를 통해 진행합니다.
- 작성자 본인을 포함하여 최소 1명 이상 변경 내용을 확인합니다.
- 공개 가능한 자료만 GitHub에 업로드합니다.

## 2. Repository 구조

```text
ax-job-matching-agent/
├── .github/
│   ├── workflows/
│   └── pull_request_template.md
├── backend/
│   ├── src/job_matching/   # Python 패키지 (domain, application, infrastructure, presentation, shared)
│   ├── tests/
│   └── README.md
├── internal/              # Private Docs submodule (gitlink만 추적)
├── lab/
│   ├── docs/
│   ├── research/
│   └── README.md
├── guides/
├── .gitmodules
├── AGENTS.md              # 공통 작업 규칙 (사람·코딩 에이전트)
├── CLAUDE.md              # AGENTS.md 참조
├── CONTRIBUTING.md
└── README.md
```

패키지 내부 구조와 계층 책임은 [Architecture Guide](guides/architecture-guide.md)를 참고합니다.

## 3. 작업 영역

| 영역 | 관리 대상 |
| --- | --- |
| lab/docs | 기획, 회의록, 설계, 스키마 |
| lab/research | 기업 및 직무 조사자료 |
| backend/src | 서비스 코드 |
| backend/tests | 서비스 테스트와 공개 테스트 fixture |
| guides | 협업 규칙 |
| .github 및 루트 설정 | 공통 환경 및 CI |
| internal | Private Docs submodule. 내용은 공개 저장소에 커밋하지 않음 |

브랜치 이름에 따른 변경 가능 폴더 제한은 없습니다.
폴더는 자료의 역할에 맞게 사용합니다.

실험 폴더 및 추가 하위 폴더는 실제 필요성이 발생하면 생성합니다.

## 4. 자료 관리 원칙

- 조사 원본과 실제 서비스 실행 데이터를 구분합니다.
- 기업 조사자료에는 출처와 조사일을 기록합니다.
- 확정된 설계와 개인 제안을 구분합니다.
- 기존 공통 자료를 수정할 경우 변경 근거를 기록합니다.
- 불필요한 폴더를 미리 생성하지 않습니다.
- 공통 구조 변경은 팀원과 협의합니다.

## 5. 보안

본 Repository는 Public입니다.

다음 자료는 커밋하지 않습니다.

- API Key 및 인증 정보
- 환경변수 파일
- 실제 지원자 개인정보
- 외부 공개 권한이 없는 자료
- 민감한 LLM 호출 로그

공개 불가 자료는 Private Docs 저장소에서 관리하고,
이 저장소에는 internal/ submodule로만 연결합니다.
internal/이 유일한 공식 연결 경로이며, 예전의 로컬 private-docs/ 폴더는 사용하지 않습니다.

초기화, 갱신, 권한 및 공개 범위는 [Submodule Guide](guides/submodule-guide.md)를 따릅니다.

.gitignore는 접근 제어 기능이 아니므로 강제 추가하지 않습니다.

## 6. 세부 가이드

- [AGENTS.md](AGENTS.md) — 공통 작업 규칙
- [Architecture Guide](guides/architecture-guide.md)
- [Submodule Guide](guides/submodule-guide.md)
- [Git Workflow](guides/git-workflow.md)
- [Code Convention](guides/code-convention.md)
- [Commit Convention](guides/commit-convention.md)
- [Langfuse Guide](guides/langfuse-guide.md)
- [CI Guide](guides/ci-guide.md)

## 7. 자동화 및 검증

GitHub Rulesets와 GitHub Actions를 활용하여
협업 규칙과 코드 품질을 관리합니다.

### GitHub Rulesets

- branch-naming은 비활성화되어 있으며 브랜치 이름을 강제하지 않음
- protect-main은 유지
- main 직접 Push, Force Push 및 삭제 금지
- Pull Request를 통한 main 반영 필수

### GitHub Actions

- 변경 파일의 비공개 파일 여부 검증
- PR 대상이 main인지 검증
- Ruff Lint 및 Format 검사
- uv 의존성 및 Lock 파일 검증
- Pytest 단위 테스트
- Actionlint Workflow 문법 검사
- Gitleaks 비밀정보 검출
- 비공개 폴더(private-docs/) 추적 및 internal/ submodule 경계 검사

CI 구축 및 정상 작동 검증 후 Required Status Checks를
활성화하여 모든 필수 검사를 통과한 PR만 병합하도록 합니다.

세부 실행 방법 및 오류 해결 방법은
[CI Guide](guides/ci-guide.md)를 참고합니다.

## 8. CI 검증

Pull Request를 생성하면 다음 Workflow가 자동으로 실행됩니다.

- Repository Policy
- Code Quality

검증에 실패하면 PR의 Checks 탭에서 원인을 확인하고
동일한 작업 브랜치에서 수정 후 다시 Push합니다.

PR 정보를 수정하면 Repository Policy 검사가 다시 실행됩니다.

세부 검증 항목 및 로컬 실행 방법은
[CI Guide](guides/ci-guide.md)를 참고합니다.
