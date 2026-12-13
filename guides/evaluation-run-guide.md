# Evaluation Run Guide

실제 서류로 배치 평가를 돌리는 방법이다(WBS 7.1 테스트셋 끝까지 돌리기, 7.5 포트폴리오 공정성 검증).
합성 데이터로 화면을 확인하는 경로는 [Local Demo Batch Guide](local-demo-batch-guide.md)이고, 두 경로는 코드도 명령도 따로다.

| | 데모 (`python -m job_matching.demo`) | 실제 평가 (`python -m job_matching.evaluate`) |
|---|---|---|
| 지원자 | 코드 안의 합성 12명 | 접수 파일(`--applications`) |
| 문서 | 메모리 안의 합성 텍스트 | Google Drive (MCP 기본, `--api-fallback`이면 Drive API 보완) |
| 파서 · 마스킹 | 대역 | KorDoc · 규칙 기반 마스킹 |
| 근거 추출 · 평가 · 충돌 검토 · 질문 | 대역 | OpenAI 모델 + Langfuse 프롬프트 |
| 보상 참고 | 대역 | Salary MCP 서버 |
| 카드 | 메모리 | 기본은 로컬 폴더(`--publisher local --cards-dir`). `--publisher notion`은 Notion MCP 서버의 카드 도구로 쓴다(승인 뒤) |
| 결과 JSON | `synthetic: true` | `synthetic: false` |

> 실제 평가는 Drive · OpenAI · Langfuse · Salary MCP를 실제로 부른다. **사람의 승인 뒤에만 실행한다.**
> 접수 파일 · 카드 폴더 · 결과 JSON에는 지원자 이름과 근거 인용이 들어가므로 어느 저장소에도 올리지 않는다.

## 1. 준비

1. `.env` (값은 출력하지 않는다)
   - 정책: `JOB_MATCHING_POLICY_DIR` (비공개 정책 폴더, 따옴표 없이)
   - 체크포인트: `JOB_MATCHING_CHECKPOINTER=postgres`와 `DATABASE_URL` (`resume`·`show`를 쓰려면 postgres)
   - 모델: `JOB_MATCHING_LLM_PROVIDER=openai`, `JOB_MATCHING_LLM_MODEL=gpt-6-luna`, `JOB_MATCHING_LLM_REASONING_EFFORT=medium`, `OPENAI_API_KEY`
   - 프롬프트 이름: `JOB_MATCHING_PROMPT_EXTRACTION`·`_TECH_LEAD`·`_HR_AGENT`·`_SCREENING`·`_CHAIR`·`_QUESTIONS`와 `LANGFUSE_*`, `JOB_MATCHING_PROMPT_LABEL`
   - KorDoc: `JOB_MATCHING_KORDOC_NODE_PATH`, `JOB_MATCHING_KORDOC_CLI_PATH`, `JOB_MATCHING_KORDOC_TIMEOUT_SECONDS` (출력 markdown, OCR off가 기본)
   - Drive: `GOOGLE_*` ([Local Google Drive Guide](local-google-drive-guide.md)), 보상: `SALARY_MCP_URL`·`SALARY_MCP_AUTH_TOKEN` (서버를 먼저 띄운다)
2. KorDoc 엔진: [KorDoc Parser Guide](kordoc-parser-guide.md) §2.
3. 접수 파일 (YAML 또는 JSON, 저장소 밖에 둔다)

   ```yaml
   applications:
     - {id: A01, name: 지원자 이름, track: 경력, resume_ref: <Drive 파일 ID>}
     - {id: A02, name: 지원자 이름, track: 신입, resume_ref: <Drive 파일 ID>, portfolio_ref: <Drive 파일 ID>}
   ```

   `track`은 `신입`·`경력`만 받는다(분류 기준은 미결이라 접수 값을 그대로 쓴다). 오류 메시지에는 필드 위치만 나오고 값은 나오지 않는다.

## 2. 실행

```bash
uv run --locked python -m job_matching.evaluate run \
  --applications <접수 파일> --cards-dir <카드 폴더> \
  --io-retries N --llm-retries N --output-fix-attempts N [--backoff-seconds S] \
  [--batch-id ID] [--api-fallback] [--out <결과 JSON>]
uv run --locked python -m job_matching.evaluate resume --batch-id ID --cards-dir <카드 폴더> --io-retries N --llm-retries N --output-fix-attempts N
uv run --locked python -m job_matching.evaluate show --batch-id ID [--out <결과 JSON>]
```

- 재시도·재요청 횟수는 운영 값이 아직 정해지지 않아(Architecture Guide §7) 기본값 없이 매번 넘긴다.
- 설정이 빠지면 Drive·KorDoc·모델을 열기 전에 빠진 이름을 알리고 멈춘다.
- 여섯 프롬프트는 문서를 열기 전에 한 번씩 조회한다. 하나라도 Langfuse에 없으면(근거 추출 프롬프트는 아직 작성 전) 그 환경변수 이름(`JOB_MATCHING_PROMPT_EXTRACTION` 등)을 알리고 멈춘다. 임시 프롬프트로 대체하거나 등록하지 않는다.
- 카드 발행처: `--publisher local`(기본, `--cards-dir` 필수) 또는 `--publisher notion`. notion은 `NOTION_MCP_URL`·`NOTION_MCP_AUTH_TOKEN`만 읽고, 서버가 `NOTION_MCP_CARD_WRITES=true`로 떠 있어야 하며, 스키마가 설계와 다르면 서버가 쓰기를 거부한다([Notion Schema Guide](notion-schema-guide.md)). PROD는 `NOTION_PROD_WRITES_ENABLED=true`(별도 승인) 없이는 서버가 시작하지 않는다.
- 실행 추적: `JOB_MATCHING_TRACING_ENABLED=true`이면 `run`·`resume`이 메타데이터만 Langfuse로 보낸다([Langfuse Guide](langfuse-guide.md) §8). 기본은 꺼짐.
- 결과 JSON은 `BatchReport`(데모와 같은 모양, `synthetic: false`)다. 카드는 `<카드 폴더>/<배치>--<지원자>.md`와 `cards.json`에 쓰인다.

## 3. 파이프라인

Drive → KorDoc(markdown) → 규칙 기반 마스킹 → 근거 추출(LLM) → 근거 장부 검증 → Tech Lead·HR Agent 평가 → 합의(Screening·Chair) → 점수 → (Unknown이면 포트폴리오 보충) → 보상 참고 → 순위·선별 → 질문 → 카드

- **마스킹** (`infrastructure/privacy/rule_masker.py`): 지원자 이름(접수 파일의 이름, 글자 사이 공백 포함), 주민등록번호, 전화번호, 이메일, 이름표가 붙은 개인 항목(성별·나이·생년월일·주소·국적·병역·혼인·가족·종교 등)을 `[이름]`·`[연락처]`·`[가림]` 같은 표시로 바꾼다. 경력 날짜·회사·링크는 근거라 남긴다. 이름표 없이 쓴 다른 사람 이름이나 주소는 잡지 못한다(§7).
- **근거 추출** (`application/evidence.py`의 `FactExtractor`, #36): 프롬프트 변수 `posting`, `criteria`, `document_kind`, `document`(마스킹된 글), `known_fact_ids`, `feedback`. 사실 ID(F번호)·서류 종류·희망 연봉이 가리키는 사실은 코드가 붙인다. 인용이 원문에 없으면 장부가 거절하고, 그 이유를 `feedback`으로 붙여 `--output-fix-attempts`만큼 다시 묻는다.
- 평가자·충돌 검토·질문은 영민 님의 `Judge`·`Reviewer`·`QuestionDrafter`를 그대로 쓴다.

## 4. 7.1 · 7.5에 쓰는 법

- 7.1: 테스트셋 접수 파일로 `run` → 결과 JSON의 순위·선별·질문·카드를 비공개 기대값(`internal/checks/testset`)과 비교한다.
- 7.5: 같은 지원자를 포트폴리오 있음·없음 두 접수(다른 `id`)로 넣거나, 동일 내용 대조군 문서를 함께 넣어 `supplement`·`score`·`rank`를 비교한다. 결과는 공개 저장소에 올리지 않는다.
