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
├── lab/
│   ├── docs/
│   ├── research/
│   └── README.md
├── agent/
│   ├── src/
│   ├── data/
│   ├── tests/
│   └── README.md
├── guides/
├── private-docs/     # Local only, Gitignored
├── .gitignore
├── CONTRIBUTING.md
└── README.md
```

## 3. 작업 영역

| 영역                 | 관리 대상                  | 브랜치   |
| -------------------- | -------------------------- | -------- |
| lab/docs             | 기획, 회의록, 설계, 스키마 | lab/\*   |
| lab/research         | 기업 및 직무 조사자료      | lab/\*   |
| agent/src            | 서비스 코드                | agent/\* |
| agent/data           | 실행용 및 평가용 데이터    | agent/\* |
| agent/tests          | 서비스 테스트              | agent/\* |
| guides               | 협업 규칙                  | chore/\* |
| .github 및 루트 설정 | 공통 환경 및 CI            | chore/\* |
| private-docs         | 공개 불가 자료             | Git 제외 |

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

공개 불가 자료는 private-docs/에서 로컬 관리합니다.

Clone 후 필요하면 private-docs/를 직접 생성합니다.
해당 폴더는 팀원 간 자동 공유되지 않습니다.

.gitignore는 접근 제어 기능이 아니므로 강제 추가하지 않습니다.

## 6. 세부 가이드

- [Git Workflow](guides/git-workflow.md)
- [Code Convention](guides/code-convention.md)
- [Commit Convention](guides/commit-convention.md)
- [Langfuse Guide](guides/langfuse-guide.md)
- [CI Guide](guides/ci-guide.md)

## 7. 자동화 및 검증

GitHub Rulesets와 GitHub Actions를 활용하여
협업 규칙과 코드 품질을 관리합니다.

### GitHub Rulesets

- 허용된 이름의 브랜치만 생성 및 업데이트 가능
- main 직접 Push, Force Push 및 삭제 금지
- Pull Request를 통한 main 반영 필수

### GitHub Actions

- 브랜치 이름 및 변경 경로 검증
- PR 대상 및 Self Review 검증
- Ruff Lint 및 Format 검사
- uv 의존성 및 Lock 파일 검증
- Pytest 단위 테스트
- Actionlint Workflow 문법 검사
- Gitleaks 비밀정보 검출
- private-docs 추적 여부 검사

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

PR의 Self Review 항목을 수정하면
Repository Policy 검사가 다시 실행됩니다.

세부 검증 항목 및 로컬 실행 방법은
[CI Guide](ci-guide.md)를 참고합니다.
