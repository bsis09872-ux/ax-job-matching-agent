# AX JOB MATCHING AGENT · BatchReport 미리보기

저장소 루트에서 기존 Python 환경으로 실행합니다.

```powershell
$env:PYTHONPATH = "$PWD/backend/src"
uv run --locked python -m job_matching.presentation.preview
```

[로컬 대시보드](http://127.0.0.1:8765/)에서 트랙을 선택합니다. 종료하려면 Ctrl+C를 누릅니다.

## 합성 보고서

- BatchReport v1의 synthetic 값이 true인 JSON만 사용합니다. 로컬 backend/tests/fixtures/demo/batch-report.json을 먼저 읽습니다. 파일이 없으면 로컬 Git의 origin/feat/local-batch-wiring에서 같은 경로를 읽습니다. 네트워크 요청은 없습니다.
- 별도 worktree나 새로 생성한 파일을 쓰려면 실행 전에 환경 변수 BATCH_REPORT_PATH에 해당 JSON의 절대 경로를 지정합니다. 파일을 교체한 뒤 페이지를 새로고침하면 새 보고서가 반영됩니다. 경로가 잘못되면 오류를 표시합니다.
- 점수·순위·선별·제외 사유는 보고서 값을 표시합니다. 평가 카드 본문은 공통 렌더러가 생성한 card_markdown입니다. 카드가 없는 지원자에게 임의로 카드를 만들지 않습니다.
- 배치 화면은 합성 보고서를 재생합니다. 실제 평가·연동·발행을 수행하지 않습니다. 재생 진행률은 같은 탭에서만 유지합니다.
- 구분별 목표 인원을 변경한 경우 기존 Domain의 select_scope로 모의 선별 목록만 만듭니다. 보고서와 카드 원문은 변경하지 않습니다. 순위가 없는 트랙은 목표를 입력할 수 없습니다. 원래 목표로 재생하면 보고서의 선별 상태로 돌아갑니다.

## 오프라인 검증

같은 환경에서 `uv run --locked python -m unittest job_matching.presentation.test_preview`를 실행합니다.
