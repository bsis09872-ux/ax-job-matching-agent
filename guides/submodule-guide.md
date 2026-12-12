# Submodule Guide

Private Docs 저장소는 이 저장소의 `internal/`에 Git submodule로 연결된다.
`internal/`이 Private Docs의 유일한 공식 연결 경로이며, 예전의 로컬 `private-docs/` 폴더는 더 이상 쓰지 않는다.

## 1. 무엇이 공개되는가

- 공개 저장소에는 `.gitmodules`(경로와 URL)와 gitlink(참조 commit SHA)만 기록된다.
- 따라서 Private 저장소의 **URL과 참조 SHA는 공개**되고, **내용은 공개되지 않는다.**
- `internal/` 안의 파일을 공개 저장소에 복사하거나 일반 파일로 커밋하지 않는다. CI가 이를 막는다.

## 2. 접근 권한

- Private Docs 저장소에 read 권한이 있는 GitHub 계정이 필요하다.
- 인증은 각자 로컬의 Git Credential Manager 또는 `gh auth login`을 쓴다.
- 토큰을 `.gitmodules`, URL, 환경변수 파일, 문서에 적지 않는다.

## 3. 새로 clone할 때

```bash
git clone https://github.com/bsis09872-ux/ax-job-matching-agent.git
cd ax-job-matching-agent
git submodule update --init internal     # 권한이 있을 때만
uv sync --locked
```

`--recurse-submodules`로 clone해도 된다. 권한이 없으면 `internal/`은 빈 폴더로 남고, 공개 범위의 작업은 그대로 할 수 있다(§6).

## 4. 기존 clone을 최신으로 맞출 때

```bash
git switch main
git pull --ff-only origin main
git submodule update --init internal     # main이 가리키는 SHA로 맞춘다
uv sync --locked
```

`git submodule update`는 공개 저장소가 기록한 SHA로 `internal/`을 맞춘다(detached HEAD).
Private 저장소의 최신 main을 자동으로 따라가지 않는다.

예전에 만든 로컬 `private-docs/` 폴더가 남아 있다면, 필요한 자료가 Private Docs 저장소에 있는지 확인한 뒤 지운다.
`internal/`과 함께 이중으로 운영하지 않는다.

## 5. Private 변경을 공개 저장소에 반영할 때

1. Private Docs 저장소의 변경은 그 저장소의 규칙(PR)으로 먼저 반영된다. 이 저장소 작업에서 Private 저장소를 수정하거나 push하지 않는다.
2. 공개 저장소에서 작업 브랜치를 만든다.
3. 반영할 commit으로 `internal/`을 옮긴다.

   ```bash
   git -C internal fetch origin
   git -C internal checkout <private-commit-sha>
   git add internal
   git commit -m "chore(repo): update internal submodule to <short-sha>"
   ```

4. PR 본문에 어떤 Private 변경을 반영하는지 **공개해도 되는 수준으로만** 적는다(비공개 정책 값이나 내부 경로를 적지 않는다).

gitlink 변경은 정책 버전 변경과 같다. 같은 평가 결과를 재현하려면 같은 SHA를 써야 한다.

## 6. 공개 CI와 Private 개발 환경

| | 공개 CI · 권한 없는 환경 | Private 개발 환경 |
|---|---|---|
| `internal/` | 받지 않음 (`submodules: false`) | `git submodule update --init internal` |
| 정책 | 테스트 fixture의 가짜 값 | `JOB_MATCHING_POLICY_DIR`가 가리키는 Private 정책 파일 |
| 가능한 작업 | 공개 테스트 전체, 린트, 구조·어댑터·그래프 개발 | 위 작업 + 실제 정책으로 실행 |
| Private 자격증명 | 쓰지 않음 | 개인 로컬 인증만 |

공개 PR에는 Private 접근 권한을 주지 않는다. 공개 테스트는 submodule 없이 통과해야 한다.

## 7. 정책이 없을 때의 동작

정책이 필요한 실행에서 다음 경우 `PrivateResourceUnavailable` 오류가 나고 실행이 멈춘다. 기본값으로 대체하지 않는다.

- `JOB_MATCHING_POLICY_DIR`를 설정하지 않음
- 가리키는 폴더가 없음
- 폴더가 비어 있음 (submodule을 초기화하지 않은 경우)

정책 파일이 있지만 이름이 잘못됐거나, 파일이 없거나, YAML이 깨졌거나, 매핑이 아니면 `PolicyError`가 난다.

## 8. CI가 검사하는 것

- `internal`은 정확히 하나의 gitlink(mode 160000)여야 한다. 그 아래 일반 파일이 추적되면 실패한다.
- `.gitmodules`에는 `internal` submodule 하나만, 허용된 URL로 있어야 한다.
- Repository Policy는 PR 변경 파일 중 `internal/` 아래 경로를 거부한다.
- 방어용으로 `private-docs/`, `secrets/`, `.env*`(예시 파일 제외), `.pem`, `.key` 추적도 계속 막는다.
