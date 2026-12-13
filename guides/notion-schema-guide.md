# Notion Schema Guide

Notion 평가 카드 DB의 속성을 [Notion Card Design](../lab/docs/notion-card-design.md) §3 (v3, 속성 15개)과 맞추는 명령의 사용법이다.
기준 정의는 `backend/src/job_matching/infrastructure/notion/schema.py`의 `CARD_PROPERTIES` 하나다.

## 1. 원칙

- 기본은 **dry-run**이다. 읽기만 하고 아무것도 바꾸지 않는다.
- dry-run은 DEV와 PROD 모두에서 실행할 수 있다(읽기 전용).
- 적용(`--apply`)은 **DEV에서** 실행한다. PROD 쓰기는 별도의 명시적 활성화 설정 없이는 잠겨 있어(기본 잠김), `NOTION_ENV=prod`이면 Notion 클라이언트를 만들기 전에 거부한다(종료 코드 3). 명령줄에는 PROD 쓰기를 켜는 옵션이 없다. DEV DB ID가 PROD DB ID와 같아도 거부한다.
- 적용은 **빠진 속성과 빠진 select 선택지만 추가**한다. 있는 속성·선택지는 지우지 않고 이름·타입·색을 바꾸지 않는다(있는 선택지는 그대로 다시 보낸다).
- 타입이 다른 속성이나 이름이 다른 title 속성이 있으면 `blocked`로 보고하고 아무것도 바꾸지 않는다. 사람이 Notion에서 고친 뒤 다시 실행한다.
- **타입은 자동으로 바꾸지 않는다.** 예를 들어 `이력서 원본`을 rich_text에서 url로 바꾸기로 정해지면 기존 DB는 `blocked`로 보고된다. 이 전환은 값 옮기기를 포함한 별도 마이그레이션 절차가 필요하고, 아직 정하지 않았다(카드 설계 §8 미결 항목).
- 카드 발행 도구도 스키마에 빠진 속성이나 타입 불일치가 있으면 쓰지 않고 거부한다. 발행 전에 이 명령으로 스키마를 맞춘다.
- 출력에는 환경 이름, 속성 이름·타입·선택지만 나온다. 토큰, DB ID, 페이지 값은 나오지 않는다.

## 2. 준비

저장소 루트 `.env`에 Notion 값을 채운다(커밋하지 않는다). 명령은 `.env`를 `override=False`로 읽으므로, 셸에 설정한 값이 먼저다.

```dotenv
NOTION_ENV=dev
NOTION_DEV_TOKEN=<DEV integration 토큰>
NOTION_DEV_DATABASE_ID=<DEV 카드 DB ID>
```

## 3. 절차: dry-run → 승인 → DEV 적용 → 재검사

1. **dry-run** — 계획을 출력한다.

   ```bash
   VIRTUAL_ENV= uv run --locked python -m job_matching.notion_schema
   ```

   출력 예(합성):

   ```text
   notion card schema · environment: dev · mode: dry-run
     add      트랙 (select) — options: 신입, 경력
     add      순위 (number)
     add      HR 결정 (select) — add options: 보류, 미진행
     blocked  대표 점수 (number) — actual: rich_text
   summary: add 3 · blocked 1
   ```

   | 동작 | 뜻 |
   |---|---|
   | `add` | 빠진 속성, 또는 있는 select의 빠진 선택지. `--apply`가 추가한다 |
   | `blocked` | 타입이 다르거나 title 이름이 다르다. 적용을 막는다. 사람이 고치거나 별도 마이그레이션으로 다룬다 |

2. **승인** — dry-run 출력을 팀에 공유하고 적용 승인을 받는다. `blocked`가 있으면 먼저 사람이 고치고 dry-run을 다시 한다.
3. **DEV 적용** — 승인 뒤에만 실행한다.

   ```bash
   VIRTUAL_ENV= uv run --locked python -m job_matching.notion_schema --apply
   ```

   적용 직전에 스키마를 다시 읽어 비교하고, 적용 뒤에 다시 검사한 결과(`mode: after apply`)를 출력한다.
4. **재검사** — dry-run을 한 번 더 실행해 `nothing to do`(종료 코드 0)를 확인한다.

PROD 적용은 DEV 검증을 마친 뒤 별도 승인을 받고, 그 작업 동안만 `NOTION_PROD_WRITES_ENABLED=true`를 켠 상태에서만 가능하다(기본 false, 명령줄 옵션은 없다). 같은 설정이 Notion MCP 서버의 PROD 카드 쓰기도 잠근다.

## 4. 종료 코드

| 코드 | 뜻 |
|---|---|
| 0 | 스키마가 설계와 같다 |
| 1 | 설정 오류 또는 Notion API 오류 (상태 코드와 오류 코드만 출력) |
| 2 | 바꿀 것이 남았다 (dry-run의 `add`) |
| 3 | 거부 또는 차단 (PROD 쓰기 잠김, `blocked`) |
