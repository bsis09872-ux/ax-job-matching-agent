# Notion Schema Guide

Notion 평가 카드 DB의 속성을 [Notion Card Design](../lab/docs/notion-card-design.md) §3 (v3, 속성 15개)과 맞추는 명령의 사용법이다.
기준 정의는 `backend/src/job_matching/infrastructure/notion/schema.py`의 `CARD_PROPERTIES` 하나다.

## 1. 원칙

- 기본은 **dry-run**이다. 읽기만 하고 아무것도 바꾸지 않는다.
- 적용(`--apply`)은 **`NOTION_ENV=dev`일 때만** 실행된다. `prod`이면 Notion 클라이언트를 만들기 전에 거부한다(종료 코드 3). DEV DB ID가 PROD DB ID와 같아도 거부한다.
- 적용은 **빠진 속성만 추가**한다. 있는 속성은 지우지 않고, 이름·타입·선택지를 바꾸지 않는다.
- 타입이 다른 속성이나 이름이 다른 title 속성이 있으면 `blocked`로 보고하고 아무것도 바꾸지 않는다. 사람이 Notion에서 고친 뒤 다시 실행한다.
- 있는 select 속성에 선택지가 모자라면 `manual`로 보고만 한다. 사람이 Notion에서 추가한다.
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
     blocked  대표 점수 (number) — actual: rich_text
   summary: add 2 · blocked 1 · manual 0
   ```

   | 동작 | 뜻 |
   |---|---|
   | `add` | 빠진 속성. `--apply`가 추가한다 |
   | `blocked` | 타입이 다르거나 title 이름이 다르다. 적용을 막는다. 사람이 고친다 |
   | `manual` | 있는 select에 선택지가 모자란다. 사람이 추가한다 |

2. **승인** — dry-run 출력을 팀에 공유하고 적용 승인을 받는다. `blocked`가 있으면 먼저 사람이 고치고 dry-run을 다시 한다.
3. **DEV 적용** — 승인 뒤에만 실행한다.

   ```bash
   VIRTUAL_ENV= uv run --locked python -m job_matching.notion_schema --apply
   ```

   적용 직전에 스키마를 다시 읽어 비교하고, 적용 뒤에 다시 검사한 결과(`mode: after apply`)를 출력한다.
4. **재검사** — dry-run을 한 번 더 실행해 `nothing to do`(종료 코드 0)를 확인한다.

PROD 적용은 이 명령으로 하지 않는다. DEV 검증을 마친 뒤 별도 승인과 절차로 정한다.

## 4. 종료 코드

| 코드 | 뜻 |
|---|---|
| 0 | 스키마가 설계와 같다 |
| 1 | 설정 오류 또는 Notion API 오류 (상태 코드와 오류 코드만 출력) |
| 2 | 바꿀 것이 남았다 (dry-run의 `add`, 또는 `manual`) |
| 3 | 거부 또는 차단 (`NOTION_ENV`가 dev가 아님, `blocked`) |
