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
