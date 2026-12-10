# Commit Convention

Conventional Commits 형식을 기반으로 작성합니다.

## 1. 기본 형식

```text
type(scope): subject
```

- type: 변경 유형
- scope: 변경 영역
- subject: 변경 내용 요약

## 2. Commit Types

| Type | 설명 |
|---|---|
| feat | 기능 추가 |
| fix | 오류 수정 |
| docs | 문서 작성 및 수정 |
| refactor | 동작 변경 없는 코드 개선 |
| test | 테스트 추가 및 수정 |
| chore | 환경 및 관리 작업 |
| ci | CI/CD 설정 |
| style | 코드 형식 수정 |
| perf | 성능 개선 |
| revert | 변경 사항 되돌리기 |

## 3. Scope

| Scope | 설명 |
|---|---|
| lab | 조사 및 설계 |
| agent | 서비스 코드 및 데이터 |
| repo | 공통 환경 및 협업 문서 |
| ci | 자동화 설정 |

경로와 Scope의 대응은 6절을 따릅니다.
guides, docs, src, workflows는 Scope로 쓰지 않습니다.

## 4. 작성 예시

```text
docs(lab): add Toss company research
docs(lab): define candidate schema
docs(lab): update meeting notes

feat(agent): implement screening node
fix(agent): handle invalid LLM output
test(agent): add screening test cases

chore(repo): configure gitignore
docs(repo): add collaboration guide
ci(repo): configure lint checks
```

## 5. 작성 원칙

- Type과 Scope는 영어 소문자로 작성합니다.
- Subject는 한국어 또는 영어로 작성할 수 있습니다.
- 변경 내용을 명확하고 간결하게 작성합니다.
- 서로 다른 목적의 변경 사항은 커밋을 구분합니다.
- 커밋 전에 git diff --cached로 변경 내용을 확인합니다.
- update, test, 수정 등 모호한 메시지만 사용하지 않습니다.

GitHub의 자동 생성 Merge commit은 이 형식의 예외로 둡니다.

파일 이름을 바꾸거나 파일을 옮기는 커밋은 6절을 따릅니다.

## 6. 파일 이름 변경

파일 이름을 바꾸거나 파일을 옮길 때의 커밋 규칙입니다.
맞는 이름은 [Code Convention](code-convention.md) 8절을 따릅니다.

### 커밋 분리

이름 변경과 내용 변경은 커밋을 나눕니다.
Git은 커밋에 rename을 따로 저장하지 않습니다.
diff가 삭제와 추가의 유사도로 rename을 판별합니다.
이름만 바꾼 커밋은 내용이 같아 git log --follow와 blame이 이어집니다.
같은 커밋에서 본문까지 크게 고치면 삭제 후 새 파일로 보일 수 있습니다.

이름만 바꾸는 커밋에서는 git mv를 사용합니다.

```text
git mv agent/src/screeningNode.py agent/src/screening_node.py
git diff --cached
git commit -m "refactor(agent): rename screeningNode.py to screening_node.py"
```

내용 수정은 다음 커밋에서 합니다.

```text
refactor(agent): rename screeningNode.py to screening_node.py
refactor(agent): validate screening node output
```

같은 영역에서 같은 목적의 이름 정리는 한 커밋으로 묶을 수 있습니다.
영역이 다르면 커밋과 브랜치를 나눕니다.

check_policy.py가 허용하는 변경 경로:

| 브랜치 | 경로 |
|---|---|
| lab/* | lab/ |
| agent/* | agent/ |
| chore/* | .github/, guides/, 허용된 루트 파일 |

lab/과 agent/를 한 브랜치에서 동시에 옮기면 경로 검사를 통과하지 못합니다.
영역 간 이동은 허용 경로를 바꾼 뒤 별도 작업으로 합니다.

### Type과 Scope

Scope는 3절의 lab, agent, repo, ci만 사용합니다.
Scope는 바뀌는 폴더의 영역에 맞춥니다.
폴더 이름 자체를 Scope로 쓰지 않습니다.

| 경로 | 이름만 변경할 때의 Type | Scope |
|---|---|---|
| lab/ 문서 | docs | lab |
| lab/ 그 외 파일 | refactor | lab |
| agent/ 코드, 데이터 | refactor | agent |
| agent/tests/ | test | agent |
| guides/ | docs | repo |
| 허용된 루트 문서 | docs | repo |
| 허용된 루트 설정 | chore | repo |
| .github/ | ci | ci |

4절의 ci(repo)는 CI 설정을 저장소 공통 작업으로 적을 때의 예시입니다.
.github/만 이름을 바꿀 때는 Scope ci를 사용합니다.

### 작성 예시

Subject에는 이전 이름과 새 이름을 적습니다.

```text
refactor(agent): rename screeningNode.py to screening_node.py
docs(lab): rename meeting note to 2026-12-09-meeting.md
docs(repo): rename Code Convention.md to code-convention.md
test(agent): rename screening test to test_screening_node.py
ci(ci): rename RepositoryPolicy.yaml to repository-policy.yml
chore(repo): rename Env.example to .env.example
docs(lab): 회의록 파일명을 2026-12-09-meeting.md로 변경
```

다음은 사용하지 않습니다.

```text
refactor(agent): update files
docs(guides): rename docs
chore(repo): 수정
refactor(src): move screening node
```

update, 수정만으로는 어떤 파일이 바뀌었는지 알 수 없습니다.
Scope guides, src는 3절에 없습니다.
guides/ 문서는 Scope repo, agent/src/ 코드는 Scope agent입니다.
