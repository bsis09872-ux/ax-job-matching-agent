# Git Workflow

## 1. 브랜치 전략

GitHub Flow를 기반으로 main 단일 통합 브랜치를 운영합니다.

dev 브랜치는 사용하지 않습니다.

| 브랜치   | 역할                       |
| -------- | -------------------------- |
| main     | 최종 통합 브랜치           |
| lab/\*   | 조사, 문서, 설계, 실험     |
| agent/\* | 서비스 개발                |
| chore/\* | 협업 가이드, 공통 설정, CI |

브랜치 이름은 소문자 kebab-case를 권장합니다.

예시:

- lab/research-toss
- lab/design-schema
- agent/feat-screening
- agent/fix-evaluation
- chore/setup-ci

## 2. GitHub Rulesets

### branch-naming

허용되지 않은 이름의 브랜치 생성과 업데이트를 차단합니다.

- Include: All branches
- Exclude: main, lab/_, agent/_, chore/\*
- Restrict creations: ON
- Restrict updates: ON
- Restrict deletions: OFF
- Bypass: None

### protect-main

main 브랜치를 보호합니다.

- Target: Default branch
- Restrict deletions: ON
- Require pull request: ON
- Required approvals: 0
- Require conversation resolution: ON
- Block force pushes: ON
- Require linear history: OFF
- Allowed merge method: Merge
- Required status checks: CI 구축 후 적용
- Bypass: None

Ruleset 설정과 실제 변경 경로 제한은 별개입니다.
브랜치별 파일 변경 범위 검증은 추후 CI로 구현합니다.

## 3. 작업 시작

항상 최신 main을 가져온 후 작업 브랜치를 생성합니다.

```bash
git switch main
git pull --ff-only origin main
git switch -c agent/feat-example
```

## 4. 작업 및 Push

```bash
git status
git diff

git add <file>
git diff --cached

git commit -m "feat(agent): add example feature"

git push -u origin agent/feat-example
```

작업 목적이 다른 변경 사항은 커밋을 구분합니다.

## 5. Pull Request

- Base branch: main
- Compare branch: 작업 브랜치
- PR Template을 작성합니다.
- 변경 파일 및 테스트 결과를 확인합니다.
- 작성자 본인을 포함하여 최소 1명 이상 검토합니다.
- 리뷰 코멘트가 있다면 해결 후 병합합니다.
- CI 도입 후에는 필수 검증을 통과해야 합니다.

GitHub는 PR 작성자의 자체 Approve를 지원하지 않습니다.
본인 검토는 Self Review 체크리스트로 기록합니다.

Self Review 자동 검증은 후속 CI 작업에서 구현합니다.

## 6. Merge

일반 Merge 방식으로 작업 커밋과 병합 이력을 보존합니다.

병합 완료 후 작업 브랜치를 정리합니다.

```bash
git switch main
git pull --ff-only origin main
git branch -d agent/feat-example
```

## 7. 주의 사항

- main 직접 Push 금지
- main Force Push 금지
- 타인의 작업 브랜치 임의 수정 금지
- 관련 없는 폴더 변경 최소화
- 비밀정보 및 개인정보 업로드 금지
- 공통 환경 변경 전 팀원과 협의

[커밋 메시지 규칙](commit-convention.md)

## 8. CI 검증

Pull Request 생성 시 다음 Workflow가 자동으로 실행됩니다.

- Repository Policy
- Code Quality

검증 실패 시 PR의 Checks 탭에서 원인을 확인하고
동일한 작업 브랜치에서 수정 후 다시 Push합니다.

PR의 Self Review 항목을 수정하면
Repository Policy 검사가 다시 실행됩니다.

Required Status Checks 활성화 후에는
모든 필수 검사를 통과해야 Merge할 수 있습니다.

세부 검증 항목 및 실행 방법은
[CI Guide](ci-guide.md)를 참고합니다.
