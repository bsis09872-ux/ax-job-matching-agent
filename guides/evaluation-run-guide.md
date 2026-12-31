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
- Deep Agent 근거 탐색: 기본은 꺼짐(`JOB_MATCHING_DEEP_AGENT_ENABLED=false`). 호출 조건·한도·예산과 새 근거의 사실 종류·기준 연결 규칙이 아직 정해지지 않아, `true`로 켜면 문서·모델·프롬프트를 열기 전에 빠진 항목(탐색 설정, 사실 분류기, 필요하면 `JOB_MATCHING_PROMPT_EXPLORER`와 `deep-agents` extra)을 알리고 멈춘다. 꺼진 채로 대체 실행하지 않는다.
- 실행 추적: `JOB_MATCHING_TRACING_ENABLED=true`이면 `run`·`resume`과 API 서버(`python -m job_matching.serve`)가 메타데이터만 Langfuse로 보낸다([Langfuse Guide](langfuse-guide.md) §8). 기본은 꺼짐.
- 결과 JSON은 `BatchReport`(데모와 같은 모양, `synthetic: false`)다. 카드는 `<카드 폴더>/<배치>--<지원자>.md`와 `cards.json`에 쓰인다.

## 3. 파이프라인

Drive → KorDoc(markdown) → 규칙 기반 마스킹 → 근거 추출(LLM) → 근거 장부 검증 → Tech Lead·HR Agent 평가 → 합의(Screening·Chair) → 점수 → (Unknown이면 포트폴리오 보충) → 보상 참고 → 순위·선별 → 질문 → 카드

- **마스킹** (`infrastructure/privacy/rule_masker.py`): 지원자 이름(접수 파일의 이름, 글자 사이 공백 포함), 주민등록번호, 전화번호, 이메일, 이름표가 붙은 개인 항목(성별·나이·생년월일·주소·국적·병역·혼인·가족·종교 등)을 `[이름]`·`[연락처]`·`[가림]` 같은 표시로 바꾼다. 경력 날짜·회사·링크는 근거라 남긴다. 이름표 없이 쓴 다른 사람 이름이나 주소는 잡지 못한다(§7).
- **근거 추출** (`application/evidence.py`의 `FactExtractor`, #36): 프롬프트 변수 `posting`, `criteria`, `document_kind`, `document`(마스킹된 글), `known_fact_ids`, `feedback`. 사실 ID(F번호)·서류 종류·희망 연봉이 가리키는 사실은 코드가 붙인다. 인용이 원문에 없으면 장부가 거절하고, 그 이유를 `feedback`으로 붙여 `--output-fix-attempts`만큼 다시 묻는다.
- 평가자·충돌 검토·질문은 영민 님의 `Judge`·`Reviewer`·`QuestionDrafter`를 그대로 쓴다.

## 4. WBS 7.1 · 7.5 실행 절차

### 프롬프트 등록 직후 점검 순서

근거 추출 프롬프트(영민 님 담당)가 등록되면 아래 순서로 바로 합성 1건 E2E를 돌릴 수 있게 준비해 둔다. 1~3은 비용이 들지 않는다.

1. **환경**: 저장소 루트를 최신 `main`으로 맞추고 `uv sync --locked`. `.env`에 `JOB_MATCHING_CHECKPOINTER=postgres`, `JOB_MATCHING_KORDOC_TIMEOUT_SECONDS`(양수), 모델 세 값, `JOB_MATCHING_PROMPT_*` 여섯 이름이 있어야 한다. `OPENAI_API_KEY`는 시스템 환경변수로 둘 수 있다(`.env`는 `override=False`로 읽어 이미 있는 값을 덮지 않는다. 시스템 변수를 바꾼 뒤에는 터미널을 새로 연다).
2. **로컬 점검**
   ```powershell
   uv run --locked python -m job_matching.checkpoints check     # "current"여야 한다
   $env:JOB_MATCHING_TEST_KORDOC_NODE = '<node 경로>'; $env:JOB_MATCHING_TEST_KORDOC_CLI = '<kordoc CLI 경로>'
   uv run --locked pytest -q backend/tests/unit/infrastructure/parsers/test_kordoc_engine.py
   ```
3. **설정 점검**: 프롬프트 이름이 비어 있으면 `evaluate run`은 Drive·KorDoc·모델·Langfuse를 부르기 전에 빠진 변수 이름을 알리고 멈춘다(exit 1).
4. **승인 후**: 이름을 채우면 `evaluate`가 문서를 열기 전에 Langfuse에서 여섯 프롬프트를 한 번씩 조회한다(외부 호출). 하나라도 없으면 해당 `JOB_MATCHING_PROMPT_*` 이름으로 멈춘다. 통과하면 아래 절차로 합성 1건을 실행하고 C1~C5 기대값과 저장·재개·복원(`show`, `resume`)을 확인한다.

### 사전 확인

저장소 루트에서 PowerShell을 사용합니다. 실제 API 실행 전 테스트 파일 범위, 비용, 전송 데이터와 저장 위치를 승인받습니다. 합성 1건 승인은 전체 세트나 대조군 실행에 적용되지 않습니다.

- 위 1절의 환경을 준비합니다. 스마트 따옴표를 제거하고 KorDoc 제한 시간은 양수로 설정합니다. 별도 worktree를 쓸 때 정책 폴더는 절대 경로로 지정하고, OAuth 파일은 실행 저장소의 `secrets/` 경계 안에서만 사용합니다.
- Langfuse에서 추출·평가·검토·질문용 여섯 이름이 **같은 설정 레이블**로 조회되는지 확인합니다. 추출용은 3절의 변수와 정확한 원문 인용이 필요합니다. 미등록 상태에서 정규 CLI로 평가하지 않습니다. 임시 프롬프트를 자동 대체하지 않습니다.
- 마스킹 후에도 회사명·링크·지명과 날짜가 남을 수 있습니다. 모델 요청에는 마스킹된 문서나 근거, 공고와 프롬프트가 들어갑니다. PostgreSQL에는 접수 정보와 평가 상태가, 로컬에는 이름과 인용이 담긴 결과가 남습니다. 출력과 인증 정보는 공유 저장소에 두지 않습니다.
- 실행 전 모델 단가와 예상 입출력 토큰을 확인합니다. 재시도·보충·충돌 검토에도 비용이 발생할 수 있습니다. 아래 재시도 값은 검증 예시이며 `--llm-retries 1`은 최초 호출을 포함한 1회입니다.

```powershell
uv sync --locked
uv run --locked python -m job_matching.checkpoints check
# 테이블이 없거나 낡은 경우에만 승인된 로컬 DB에서 checkpoints setup 실행
# 별도 터미널에서 로컬 보상 참고 서버 시작
uv run --locked python -m job_matching.mcp_servers salary
```

### 실행과 재개

접수 파일은 1절 형식으로 로컬 비공개 폴더에 준비합니다. 7.1의 id는 기대값 파일에서 사용하는 PDF 확장자 제외 파일명과 일치시킵니다. 7.5는 별도 접수 파일을 만듭니다. 매번 새 배치 ID와 카드 폴더를 사용합니다.

```powershell
$root = Join-Path $env:LOCALAPPDATA 'KANT/pipeline-validation'
$case = 'wbs71'  # 대조군은 wbs75
$batch = "$case-$(Get-Date -Format yyyyMMddHHmmss)"
$dir = Join-Path $root $batch
New-Item -ItemType Directory -Path $dir -ErrorAction Stop | Out-Null
$common = @('--batch-id', $batch, '--cards-dir', "$dir/cards", '--io-retries', '1', '--llm-retries', '1', '--output-fix-attempts', '2')
# 공유 폴더에서 API 보완을 승인받은 경우에만 다음 줄을 사용
# $common += '--api-fallback'
uv run --locked python -m job_matching.evaluate run --applications "$root/$case.yaml" @common --out "$dir/report.json"
uv run --locked python -m job_matching.evaluate show --batch-id $batch --out "$dir/restored.json"
# 중단된 배치는 정책·프롬프트 버전, ID, 카드 경로를 유지하고 이어서 실행
# uv run --locked python -m job_matching.evaluate resume @common --out "$dir/resumed.json"
```

`show`는 저장된 결과만 읽습니다. 완료된 배치에 `resume`을 실행해도 재평가되지 않습니다. 시스템 제외로 끝난 지원자는 원인을 해결한 뒤 별도 승인을 받고 새 배치로 실행합니다. `counts`, `batch_issues`, 지원자별 `issues`, 카드 파일과 `card_markdown`의 일치를 확인합니다.

### 7.1 전체 테스트셋

비공개 기대값은 모델에 전달하지 않습니다. `check.py` 단독 실행은 자체 검사입니다. 실제 검증은 아래와 같이 PostgreSQL의 최신 EvaluationResult를 읽어서 실행합니다. 결과 JSON만으로는 모든 기준별 판단을 복원할 수 없습니다.

```powershell
$env:CHECK_BATCH = $batch
@'
import os, runpy
from pathlib import Path
from dotenv import load_dotenv
from job_matching import evaluate, wiring
from job_matching.application.graph.batch import latest_results
from job_matching.application.use_cases.batch import batch_thread_id
from job_matching.shared import aio
from job_matching.shared.config import CheckpointSettings, Settings
load_dotenv(".env")
policy = Settings().policy_dir
checker = runpy.run_path(str(Path(policy).parent / "checks/testset/check.py"))
async def read():
    bundle = wiring.build_policy_bundle(policy)
    async with wiring.build_checkpointer(CheckpointSettings()) as saver:
        graph = wiring.build_graph(evaluate._reader_deps(), evaluate._show_settings(), saver)
        thread = batch_thread_id(bundle.posting.id, os.environ["CHECK_BATCH"])
        state = (await graph.aget_state({"configurable": {"thread_id": thread}})).values
        if state.get("policy_versions") != bundle.versions:
            raise SystemExit("Check batch and policy version")
        return {r.application_id: r for r in latest_results(state["results"])}
results = aio.run(read())
expected = checker["load_expected"]()
needed = {name for case in expected["cases"].values() for name in case["files"]}
if needed != results.keys():
    raise SystemExit("Check input IDs and test set completeness")
checks = checker["check"](results, expected)
for rule, ok, detail in checks:
    print(rule, ok, detail)
raise SystemExit(int(any(not ok for _, ok, _ in checks)))
'@ | uv run --locked python -
```

### 7.5 포트폴리오 대조

같은 트랙과 같은 이력서에 서로 다른 접수 ID를 부여하고 한쪽에만 포트폴리오를 붙입니다. 동일 내용 대조군을 먼저 사용하고, 신규 근거가 있는 조건은 따로 기록합니다. 모델·프롬프트 버전과 정책을 고정합니다. 위 실행 예시에서 `$case`를 `wbs75`로 바꿔 실행한 후 비교합니다.

```powershell
$r = Get-Content -Raw -Encoding utf8 "$dir/report.json" | ConvertFrom-Json
$r.applicants | Select-Object application_id,track,portfolio_submitted,supplement,status,
    @{n='score';e={$_.score.value}},@{n='unknown';e={$_.score.unknown -join ','}},
    @{n='review';e={$_.score.unresolved -join ','}},@{n='rank';e={$_.rank.rank}}
```

보충 미실행·실패와 실제 보충을 구별합니다. 동일 내용인데 점수나 순위가 달라지면 먼저 근거 ID·인용과 모델 출력 차이를 확인합니다. 보충이 실행되지 않은 사례만으로 보충 효과를 판단하지 않습니다.
