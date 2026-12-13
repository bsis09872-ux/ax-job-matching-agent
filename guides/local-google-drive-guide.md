# Local Google Drive Guide

팀원 각자의 Google 계정으로 Google Drive MCP(지원서 폴더 읽기)에 처음 인증하는 절차다.
팀이 함께 쓰는 Google Cloud 프로젝트와 OAuth 클라이언트(데스크톱 앱 유형) 하나를 쓰고, 토큰은 팀원마다 자기 PC에 따로 만든다.

| 항목 | 값 |
|---|---|
| OAuth 클라이언트 | 기존 프로젝트의 데스크톱 앱 클라이언트 (팀 공용, 새로 만들지 않는다) |
| 권한 범위 | `https://www.googleapis.com/auth/drive.readonly` 하나 (읽기 전용) |
| 클라이언트 파일 | `secrets/credentials.json` (관리자에게 받는다) |
| 토큰 파일 | `secrets/token.json` (인증 명령이 만든다, 팀원마다 다름) |
| 인증 명령 | `uv run python -m job_matching.drive_auth login` / `check` |

인증 로직은 `backend/src/job_matching/infrastructure/drive/google_drive.py`의 `authenticate()` 하나뿐이다.
`job_matching.drive_auth`는 이 함수를 그대로 호출하고, 브라우저 동의 단계만 넘겨준다.

## 1. 관리자: Google Cloud Console 사전 설정

프로젝트 소유자(또는 OAuth 설정 권한이 있는 사람)가 한 번 해 둔다. 팀원을 추가할 때는 1.2와 1.4만 다시 하면 된다.

### 1.1 API 사용 설정

**API 및 서비스 → 라이브러리**에서 두 API를 모두 사용 설정한다. Drive MCP는 Drive API와 별개로 켜야 한다.

| API | 서비스 이름 |
|---|---|
| Google Drive API | `drive.googleapis.com` |
| Google Drive MCP API | `drivemcp.googleapis.com` |

- 인증은 됐는데 호출이 `403`으로 거부되면 두 API가 모두 켜져 있는지 먼저 확인한다.
- 참고: [Configure the Drive MCP server](https://developers.google.com/workspace/drive/api/guides/configure-mcp-server), [Using OAuth 2.0 to Access Google APIs](https://developers.google.com/identity/protocols/oauth2)

### 1.2 OAuth 동의 화면(Google 인증 플랫폼)

- **대상(Audience)**
  - 팀원이 모두 같은 Google Workspace 조직이면 **내부**로 둘 수 있다. 이때는 테스트 사용자를 등록하지 않아도 된다.
  - 개인 Gmail 계정이 섞여 있으면 **외부 + 테스트** 상태로 두고, 팀원의 Google 계정을 **테스트 사용자**에 하나씩 추가한다.
    등록하지 않은 계정은 동의 화면에서 `access_denied`로 막힌다.
- **데이터 액세스**: 범위에 `.../auth/drive.readonly`만 등록한다. 쓰기 범위는 추가하지 않는다.
  이 앱은 등록된 범위와 다른 토큰을 받으면 거부하므로, 범위를 넓혀도 동작하지 않는다.
- **외부 + 테스트 상태의 제약**
  - 동의할 때 "Google에서 확인하지 않은 앱" 경고가 뜬다. 팀 내부용이라 정상이다.
  - 갱신 토큰(refresh token)이 발급 후 약 7일이 지나면 만료된다. 만료되면 팀원이 `login`을 다시 실행한다(5장).

### 1.3 OAuth 클라이언트

- **클라이언트** 목록에 있는 기존 **데스크톱 앱** 클라이언트를 쓴다. 팀원마다 새 클라이언트를 만들지 않는다.
- 데스크톱 앱 클라이언트는 리디렉션 URI를 따로 등록하지 않는다. 인증 명령이 이 PC의 빈 포트(`127.0.0.1`)로 응답을 받는다.
- OAuth 클라이언트 파일(`credentials.json`)은 관리자가 보관하고, 1.2에 등록한 승인된 팀원에게 **안전한 경로**로 직접 전달한다(6장).
  메신저 채널, 이슈, PR, 커밋, 공유 드라이브의 공개 폴더에는 올리지 않는다.
  관리자는 받은 클라이언트 파일을 안전한 곳에 따로 보관해 둔다.
- 팀원에게 프로젝트 IAM 역할은 필요 없다. 클라이언트 파일과 1.2의 등록만 있으면 인증할 수 있다.

### 1.4 Drive 폴더 공유

- 지원서 폴더를 팀원의 Google 계정에 **뷰어**로 공유한다. 앱은 읽기 전용이라 그 이상은 필요 없다.
- 폴더 ID(`GOOGLE_DRIVE_FOLDER_ID`)와 프로젝트 ID(`GOOGLE_CLOUD_PROJECT`)를 팀원에게 알려 준다.

## 2. 팀원: 준비

- `uv sync --locked`까지 마친 상태여야 한다.
- 브라우저를 열 수 있는 자기 PC에서 실행한다. 원격 셸이나 컨테이너 안에서는 동의 화면을 열 수 없다.
- 관리자에게 받은 클라이언트 파일을 `secrets/credentials.json`에 둔다. `secrets/`가 없으면 만든다.

```bash
mkdir -p secrets   # PowerShell: New-Item -ItemType Directory -Force secrets
```

`.env`(저장소 루트, 커밋하지 않음)에 다음을 채운다. 경로 두 줄은 기본값이라 바꾸지 않아도 된다.

```dotenv
GOOGLE_CLOUD_PROJECT=<관리자에게 받은 프로젝트 ID>
GOOGLE_DRIVE_FOLDER_ID=<관리자에게 받은 폴더 ID>
GOOGLE_OAUTH_CLIENT_FILE=secrets/credentials.json
GOOGLE_OAUTH_TOKEN_FILE=secrets/token.json
```

- 두 파일 경로는 `secrets/` 안이어야 하고 서로 달라야 한다. 아니면 명령이 멈춘다.
- `credentials.json`의 프로젝트가 `GOOGLE_CLOUD_PROJECT`와 다르면 명령이 멈춘다.
- 이미 셸에 같은 이름의 환경변수가 있으면 `.env`보다 그 값이 먼저다.

## 3. 팀원: 최초 인증

```bash
uv run python -m job_matching.drive_auth login
```

1. 기본 브라우저에 Google 로그인 화면이 열린다. 1.2·1.4에 등록된 **본인 계정**을 고른다.
2. "Google에서 확인하지 않은 앱" 경고가 뜨면 **고급 → (앱 이름)(으)로 이동**을 누른다(외부 + 테스트 상태일 때만).
3. Google Drive 파일 **보기** 권한을 허용한다.
4. 브라우저에 `Authorization finished` 문구가 나오면 창을 닫는다.
5. 터미널에 `drive oauth: token ready (scope drive.readonly)`가 나오면 끝이다. `secrets/token.json`이 생겼다.

- 동의를 5분 안에 마치지 않으면 명령이 실패한다. 다시 실행하면 된다.
- 이미 쓸 수 있는 토큰이 있으면 `login`은 브라우저를 열지 않고 그 토큰을 그대로 쓴다.
- 명령은 클라이언트 보안 비밀, 토큰, 계정, 인증 URL을 출력하지 않는다.

## 4. 토큰 재사용과 갱신

```bash
uv run python -m job_matching.drive_auth check   # 브라우저를 열지 않는다
```

`authenticate()`가 매번 다음 순서로 처리한다. 실제 서비스 실행도 같은 함수를 쓴다.

1. `credentials.json`이 데스크톱 클라이언트 형식이고 프로젝트가 맞는지 확인한다.
2. `token.json`이 있으면 같은 클라이언트·같은 범위(`drive.readonly`)로 발급된 것인지 확인한다. 다르면 쓰지 않고 멈춘다.
3. 접근 토큰이 만료됐으면 갱신 토큰으로 새로 받고 `token.json`을 원자적으로 바꿔 쓴다.
4. 갱신 토큰도 쓸 수 없으면 `check`와 서비스는 멈추고 `login`을 안내한다. 브라우저는 `login`만 연다.

## 5. 문제 해결

| 출력 | 원인과 조치 |
|---|---|
| `error: OAuth client file is missing` | `secrets/credentials.json`이 없다. 관리자에게 받는다 |
| `error: Credential files must be inside the local secrets directory` | `.env`의 두 경로를 `secrets/` 안으로 고친다 |
| `error: Missing project or unexpected MCP endpoint` | `GOOGLE_CLOUD_PROJECT`가 비었거나 `GOOGLE_DRIVE_MCP_URL`을 바꿨다 |
| `error: Invalid Drive identifier` | `GOOGLE_DRIVE_FOLDER_ID`가 비었거나 형식이 틀렸다 |
| `error: Unexpected OAuth client configuration` | 데스크톱 앱 클라이언트 파일이 아니다(웹 클라이언트 등). 관리자에게 확인한다 |
| `error: OAuth project does not match configuration` | 클라이언트 파일의 프로젝트와 `GOOGLE_CLOUD_PROJECT`가 다르다 |
| `error: Stored token identity, endpoint or scope differs` | 다른 클라이언트나 범위로 만든 토큰이다. `secrets/token.json`을 지우고 `login`한다 |
| `error: no usable token; run: ... login` | 토큰이 없거나 갱신 토큰이 만료·취소됐다. `login`을 실행한다 |
| `error: OAuth authorization failed` | 동의를 취소했거나 5분이 지났거나, 계정이 테스트 사용자로 등록되지 않았다(1.2) |
| `error: Unexpected granted scopes` | 동의 화면에서 Drive 권한 체크를 해제했다(`OAuth authorization failed`로 나올 수도 있다). 다시 `login`하고 권한을 허용한다 |
| `error: OAuth refresh failed` | 네트워크 문제로 갱신하지 못했다. 연결을 확인하고 다시 실행한다 |

## 6. 보안 규칙

- `secrets/`, `.env`, `credentials.json`, `token.json`은 `.gitignore` 대상이다. 강제로 추가(`git add -f`)하지 않는다.
- OAuth 클라이언트 파일(`credentials.json`)은 관리자가 승인된 팀원(1.2에 등록된 계정)에게 안전한 경로로 전달한다.
- 개인별 OAuth 토큰(`token.json`)은 팀원 사이에도 공유하지 않는다. 토큰은 각자 `login`으로 만든다.
- 코딩 에이전트는 `login`·`check`를 실행하지 않는다. 실제 Google OAuth 호출이라 사람이 직접 실행한다(AGENTS.md 5장).
- 토큰을 더 쓰지 않을 때는 `secrets/token.json`을 지우고, Google 계정 설정의 **타사 앱 및 서비스**에서 이 앱의 액세스를 삭제한다.
