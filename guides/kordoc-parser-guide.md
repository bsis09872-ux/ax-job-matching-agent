# KorDoc Parser Guide

지원서 PDF에서 글자를 꺼내는 KorDoc 어댑터(`infrastructure/parsers/kordoc_parser.py`)의 실행 환경과 미결 사항이다.
운영 조립(`wiring.open_evaluation_deps`)이 `wiring.build_kordoc_parser`로 이 어댑터를 쓴다. 그래프 테스트는 계속 Mock 파서로 돈다.

## 1. 구성

| 구성 요소 | 설치 | 비고 |
|---|---|---|
| KorDoc Python SDK (PyPI `kordoc`) | `uv sync --locked` | 외부 의존성 없음. 엔진은 설치하지 않는다 |
| Node.js 20 이상 | 각자 설치 (nvm 등) | 저장소에 넣지 않는다 |
| KorDoc 엔진 (npm `kordoc`) | 저장소 밖 폴더에 `npm i kordoc` | 확인한 버전: SDK 0.2.1, 엔진 4.25.85, Node 24 |

SDK는 엔진을 상주 워커(Node 프로세스)로 띄워 재사용한다. 어댑터는 경로를 PATH나 `KORDOC_*` 환경변수에서 찾지 않고 생성자 인자로만 받는다.

## 2. 엔진 설치 (로컬)

```bash
mkdir -p ~/kordoc-engine && cd ~/kordoc-engine
npm init -y && npm i kordoc
node --version          # v20 이상
ls node_modules/kordoc/dist/cli.js
```

Windows의 `kordoc.cmd` 같은 셸 래퍼가 아니라 `node_modules/kordoc/dist/cli.js`를 가리킨다.

## 3. 어댑터 설정

```python
from job_matching.infrastructure.parsers.kordoc_parser import (
    KordocParser,
    KordocSettings,
)

settings = KordocSettings(
    node=Path("<node 실행 파일>"),
    cli=Path("<엔진 폴더>/node_modules/kordoc/dist/cli.js"),
    output=...,  # 미결: "markdown" | "plain" | "paged" — 기본값 없음
    timeout_seconds=...,  # 미결: 문서 한 건 제한 시간(대기 포함)
)
async with KordocParser(settings) as parser:
    text = await parser.parse(pdf_bytes, kind="이력서")
```

- OCR은 기본으로 끈다(`ocr="off"`). 워커 수 기본 1, 입력 상한 20MiB.
- 워커에는 최소 환경변수(PATH, 임시 폴더, 사용자 폴더 등)와 `KORDOC_OFFLINE=1`만 넘긴다. API 키·토큰은 넘기지 않는다.
- PDF 바이트는 어댑터 전용 임시 폴더(`job-matching-kordoc-*`)에 `input.pdf`로 쓰고, 파싱이 끝나면 바로 지운다. 남은 것은 `aclose()`에서 폴더째 지운다. 원본 파일 이름은 쓰지 않는다.
- 오류는 고정 문구다: `ParserUnavailable`(Node·엔진 없음/시작 실패), `ParserTimeout`, `DocumentUnreadable`(PDF 아님, 빈 입력, 상한 초과, KorDoc가 읽지 못함), `ParserFailed`(그 밖). 엔진 출력·stderr·경로·본문은 담지 않는다.
- 운영 설정(`shared.config.KordocRuntimeSettings`): `JOB_MATCHING_KORDOC_NODE_PATH`, `JOB_MATCHING_KORDOC_CLI_PATH`, `JOB_MATCHING_KORDOC_TIMEOUT_SECONDS`는 기본값이 없어 비어 있으면 실행을 멈춘다. `JOB_MATCHING_KORDOC_OUTPUT`(기본 markdown), `JOB_MATCHING_KORDOC_OCR`(기본 off), `JOB_MATCHING_KORDOC_MAX_WORKERS`(기본 1). 엔진 SDK가 쓸 수 있는 `KORDOC_*`와 겹치지 않게 `JOB_MATCHING_` 접두사를 붙였다. 상대 경로는 저장소 루트 기준이다.

## 4. 테스트

- 단위 테스트(`backend/tests/unit/infrastructure/parsers/`)는 가짜 SDK 클라이언트로 돈다. Node·엔진·실제 문서가 필요 없다.
- 실제 엔진 확인은 선택이다. 테스트가 합성 PDF를 직접 만들어 읽는다.

```bash
JOB_MATCHING_TEST_KORDOC_NODE=<node 경로> \
JOB_MATCHING_TEST_KORDOC_CLI=<엔진>/node_modules/kordoc/dist/cli.js \
uv run --locked pytest backend/tests/unit/infrastructure/parsers/test_kordoc_engine.py
```

## 5. PoC 측정 (비공개 테스트 이력서 9건, 지표만)

| 항목 | 결과 |
|---|---|
| 글자 수 | pypdf·PyMuPDF와 거의 같음, 깨진 글자(U+FFFD) 0 |
| `plain` 옵션 | PDF 9건 모두 markdown과 글자 그대로 같음 (마크다운 기호 제거기가 아님) |
| markdown 기호 줄 비율 | 7건 0, 2건 0.33~0.44 (목록·제목) |
| 근거 인용 포함률 (`_norm(quote) in _norm(text)`) | KorDoc 출력끼리(markdown·기호 제거·plain) 모두 1.0. pypdf 인용 → KorDoc 0.89~1.0, KorDoc 인용 → pypdf 0.48~1.0 |
| 같은 내용·다른 레이아웃 쌍 유사도 | KorDoc 0.95~0.97 (기호 제거 0.96~0.98), pypdf 0.99, OCR force 0.99 |
| 페이지별 markdown을 이으면 전체 markdown | 같음 |
| 읽지 못하는 PDF | `success=False`, `PARSE_ERROR` |
| 속도 | 첫 파싱 약 1.1초(워커 기동), 이후 0.07초. OCR force는 8건 33~45초 |
| SDK `parse_bytes` | 임시 루트를 닫을 때까지 남김 → 어댑터는 쓰지 않는다 |

## 6. 미결 (결정 필요)

1. ~~출력 형식~~ → **Markdown으로 합의**(운영 기본값). 참고: markdown 그대로 / `plain`(PDF에서는 markdown과 같음) / 페이지 표시(`<!-- page N -->`). 페이지 표시는 근거를 페이지까지 추적할 수 있지만, 페이지 경계를 넘는 인용은 표시 줄 때문에 원문 포함 검사에 실패할 수 있다.
2. **OCR 정책**: 기본 끔으로 합의. 스캔본 이력서를 받을지, 받으면 `auto`로 둘지와 시간 예산.
3. **제한 시간·워커 수**: 문서 한 건 제한 시간, 재시도(`GraphSettings.io_retry`)와의 관계, 동시 워커 수.
4. **`kind`의 영향**: 이력서·포트폴리오를 같은 옵션으로 읽는다. 포트폴리오에만 OCR을 켤지 등.
5. **읽지 못하는 문서와 `min_text_chars`**: KorDoc가 읽지 못하면 예외(그래프에서 재시도 뒤 `SystemIssue(파싱)`), 읽었지만 글자가 없으면 `""`(근거 장부의 `min_text_chars` 검사가 `글자 추출 실패`로 처리). 읽지 못한 경우도 `""`로 돌려 같은 경로로 보낼지.
