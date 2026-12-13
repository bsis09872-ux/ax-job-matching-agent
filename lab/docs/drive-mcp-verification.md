# Google Drive MCP 실연결 검증 (WBS 4.2)

- 검증일: 2026-12-13
- 대상: Google Drive MCP (`https://drivemcp.googleapis.com/mcp/v1`, `/mcp/v1self`), 지원서 폴더 하나 (테스트용 PDF 9개)
- 권한: `drive.readonly` 하나. 쓰기 범위나 다른 범위로 넓히지 않았다
- 클라이언트: `mcp` 2.3.0 (`mcp.Client`, SEP-2322 입력 요청 왕복), `httpx2`
- 이 문서에는 파일 이름, 파일 ID, 계정, 토큰, 승인 문구를 적지 않는다. 숫자와 오류 종류만 남긴다

## 1. 결론

| 질문 | 답 |
|---|---|
| MCP로 9개를 받아 해시까지 맞출 수 있는가 | **예, 폴더를 소유한 계정에서.** 9/9가 Drive API의 크기·MD5와 맞고, Drive API로 받은 바이트와 같았다 |
| 공유받은 계정에서도 되는가 | **아니요.** 다운로드는 승인을 묻지 않고 `-32021`로 거절된다. `ALLOW_OWNER_ALWAYS`를 골라도 열리지 않았다 |
| 승인(form elicitation)을 지원할 수 있는가 | 예. 2026-07-28 연결(`server/discover`)이면 메타데이터·본문 읽기에서 승인 요청이 오고, 콜백으로 답할 수 있다 |
| 예전 연결(`initialize`)로는 | 승인 기능을 전달하지 못한다. 공유 파일은 모든 읽기가 `-32021` |

그래서 MCP를 기본 경로로 두고, MCP가 파일을 줄 수 없을 때만 Drive API로 보완한다(`infrastructure/drive/source.py`).

## 2. 시험 항목과 결과

### 2.1 오류 형태

| 연결 | 도구 | 공유받은 파일 | 소유한 파일 |
|---|---|---|---|
| `initialize` (2025-11-25) | `get_file_metadata` | `-32021`, `requiredCapabilities = {elicitation: {form: {}}}` | 성공 |
| `initialize` | `download_file_content` | `-32021` | 성공 |
| `server/discover` (2026-07-28) | `get_file_metadata` | 승인 요청 (form) | 성공 |
| `server/discover` | `read_file_content` | 승인 요청 (form) | — |
| `server/discover` | `download_file_content` | **`-32021`** (승인 기능을 선언해도) | 성공 |

- 승인 요청의 선택지: `ALLOW_ONCE`, `ALLOW_OWNER_ALWAYS`, `ALLOW_TOOL_ALWAYS`, `DENY_ONCE`
- 다운로드의 `-32021`은 SDK를 거치지 않은 원시 HTTP 요청으로도 같았다. 기능 선언을 `{form: {}}`, `{}` 두 가지로 바꿔도 같았다
- 오류 메시지는 문서의 고정 문구("Action could not be completed. This action requires user confirmation…")였다

### 2.2 엔드포인트

| | `/mcp/v1` | `/mcp/v1self` |
|---|---|---|
| 도구 수 | 18 | 12 |
| 공유 파일 메타데이터 | 승인 요청 | 승인 요청 |
| 공유 파일 다운로드 | `-32021` | `-32021` |

### 2.3 검색 문법 (공유받은 계정, 승인 전)

| 쿼리 | 폴더 PDF |
|---|---|
| `parentId = '<폴더>'` | 0/9 |
| `'<폴더>' in ancestors` | 0/9 |
| `sharedWithMe = true and mimeType = 'application/pdf'` | 0/9 |
| `owner = 'me' and mimeType = 'application/pdf'` | 0/9 (본인 소유 PDF는 105개) |

승인이 필요한 파일은 검색에서 조용히 빠진다.

### 2.4 `ALLOW_OWNER_ALWAYS` 승인 뒤 (공유받은 계정)

| 도구 | 결과 |
|---|---|
| `get_file_metadata` | 9/9 승인 없이 성공 |
| `read_file_content` | 9/9 다시 승인 요청 |
| `download_file_content` | 9/9 `-32021` |
| 폴더 검색 | 5/9 (첫 페이지만 읽은 결과. 소유 계정 시험에서 페이지를 끝까지 넘기면 9/9) |

승인은 소유자 단위가 아니라 도구마다 적용되는 것으로 보인다. 다운로드는 승인을 묻지 않으므로 승인을 줄 길이 없다.

### 2.5 소유권을 옮긴 뒤 (폴더 소유 계정으로 로그인)

| 항목 | 결과 |
|---|---|
| 폴더·PDF 소유 | 폴더 본인 소유, PDF 9/9 본인 소유 |
| 승인 요청 | 없음 |
| MCP 폴더 검색 (`parentId`, `ancestors`) | 9/9 (페이지를 끝까지 넘김) |
| MCP 다운로드 | 9/9. MD5·크기 일치, Drive API 바이트와 동일 |
| 기존 어댑터 검증 스크립트 | 12/12 (경계, 목록 일치, 메타데이터, `DocumentSource.fetch`, 쓰기·폴더 밖 요청 거절, 잘못된 토큰 거절) |

- 개인 Google 계정끼리 소유권을 넘기면 받는 계정이 수락해야 넘어간다. 폴더를 넘겨도 안의 파일은 따로 넘겨야 한다
- 검색 결과에 같은 파일이 페이지를 넘어 다시 나오는 경우가 문서에 있다. 페이지 크기를 작게(3) 하면 다음 페이지 표시가 되풀이되어 끝나지 않는 것도 보았다. 어댑터는 중복을 버리고, 되풀이되는 표시는 오류로 멈춘다

### 2.6 어댑터 개선 뒤 E2E (`drive_auth verify`)

| 계정 | 명령 | 결과 |
|---|---|---|
| 폴더 소유 | `verify` | protocol 2026-07-28, listing mcp (9 PDF), mcp 9 · api 0 · failed 0 |
| 공유받음 | `verify` | listing mcp (9 PDF), mcp 0 · api 0 · failed 9 (`ApprovalRequired` 9) |
| 공유받음 | `verify --api-fallback` | listing mcp (9 PDF), mcp 0 · api 9 · failed 0 |

## 3. 어댑터에 반영한 것

- 2026-07-28로 연결하고, 다른 버전이면 거절한다
- 승인 콜백(`approver`)을 받는다. 기본은 거절이고, `drive_auth verify --approve`만 사람에게 묻는다
- 오류 구분: `ApprovalRequired`(-32021) · `ApprovalDenied` · `AdminPolicyBlocked` · `ListingIncomplete`. 세션 안에서 호출자 코드가 낸 오류는 감추지 않는다. 401은 다시 로그인하라는 안내, 403은 설정 확인 안내로 바꾼다
- 접근 토큰을 세션 중에도 메모리에서 갱신하고, 401이면 한 번 갱신해 다시 보낸다
- 검색 중복을 버리고, Drive API 목록보다 적게 돌려주면 `ListingIncomplete`로 알린다
- `DriveDocumentSource`: MCP 기본, `api_fallback=True`일 때 `ApprovalRequired`·`ListingIncomplete`에서만 Drive API. 승인 거절·관리자 차단은 우회하지 않는다

## 4. 확인하지 못한 것

- OAuth 클라이언트의 "Use this client for an AI-powered agent" 설정 값 (콘솔 화면에서만 볼 수 있다. 현재 클라이언트로 MCP 호출은 동작한다)
- Workspace 관리자 정책("External data access")에 따른 차이. 검증 계정은 개인 Google 계정이다
- 승인의 지속 기간과 철회 방법 (문서에 없다)
- `download_file_content`가 승인을 묻지 않는 것이 의도된 동작인지 (문서는 외부 소유 파일이 승인을 거쳐 접근할 수 있다고만 적는다)

## 5. 참고

- [Handle user approvals (MCP elicitation)](https://developers.google.com/workspace/guides/mcp-elicitation)
- [Drive MCP server reference](https://developers.google.com/workspace/drive/api/reference/mcp)
- [Drive MCP file eligibility](https://developers.google.com/workspace/drive/api/guides/drive-mcp-server-file-eligibility)
