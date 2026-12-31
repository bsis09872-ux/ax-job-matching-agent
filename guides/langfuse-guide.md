# Langfuse Guide

## 1. 관리 목적

Langfuse를 프롬프트 원문 및 버전 관리의 단일 기준으로 사용합니다.

GitHub에 실행용 프롬프트 원문을 중복 관리하지 않는 것을 기본으로 합니다.

## 2. 관리 영역

| 대상 | 위치 |
|---|---|
| 프롬프트 원문 및 버전 | Langfuse |
| 프롬프트 조회 포트 | backend/src/job_matching/application/ports.py (PromptProvider) |
| Langfuse 어댑터 | backend/src/job_matching/infrastructure/langfuse/prompts.py |
| 입력 및 출력 스키마 | backend/src/job_matching/ (domain, application) |
| 설계 근거 및 실험 기록 | lab/docs/ |
| 실행 추적 및 평가 기록 | Langfuse 및 승인된 결과 자료 |

## 3. 프롬프트 네이밍

소문자 kebab-case를 권장합니다.

예시:

- candidate-extraction
- screening-evaluation
- technical-fit
- culture-fit
- final-assessment

실제 이름은 노드 역할 확정 후 결정합니다.

## 4. 버전 관리

권장 운영 방식:

- latest: 개발 및 수정
- staging: 통합 검증
- production: 서비스 실행
- version 고정: 실험 및 재현성 검증

실제 Label 운영 정책은 팀 합의 후 적용합니다.

## 5. 변경 시 확인 사항

- 변경 목적
- 변경한 프롬프트 버전
- 입력 및 출력 스키마 변경 여부
- 테스트 결과
- 기존 평가 결과에 미치는 영향

production Label 변경 전 팀원과 협의합니다.

## 6. 보안

- Langfuse 인증 정보는 환경변수로 관리합니다.
- 인증 정보와 실제 지원자 개인정보를 Git에 커밋하지 않습니다.
- Trace에 개인정보가 포함되지 않도록 주의합니다.

## 7. 최종 평가 및 재현성

최종 평가에서 사용한 프롬프트 이름과 버전을 기록합니다.

외부 평가자의 Langfuse 접근 및 프롬프트 Fallback 정책은
최종 서비스 실행 환경이 확정된 후 결정합니다.

## 8. 실행 추적 (tracing)

그래프 실행의 시간·토큰·비용·오류를 Langfuse에 기록합니다. **기본은 꺼져 있습니다.**
꺼져 있으면 `NoTracing`이 쓰이고 아무것도 보내지 않습니다.

### 8.1 구조

| 대상 | 위치 |
|---|---|
| 포트 (`RunTracer`, `TraceRun`, `NoTracing`) | backend/src/job_matching/application/tracing.py |
| 유스케이스 연결 (`tracer=` 인자) | backend/src/job_matching/application/use_cases/batch.py |
| 클라이언트 생성 (개인정보 보호 훅 설치) | backend/src/job_matching/infrastructure/langfuse/client.py |
| 콜백 핸들러·마스킹·내보내기 허용 목록 | backend/src/job_matching/infrastructure/langfuse/tracing.py |

- `start_batch`, `resume_batch`, `retry_publishing`, `refresh_salary`는 그래프를 실행할 때마다
  tracer의 config(LangChain 콜백, 메타데이터)를 붙이고, 실행이 끝나거나 실패하면 flush합니다.
- 콜백은 Langfuse SDK의 LangChain `CallbackHandler`를 그대로 쓰고, 오류 메시지만 오류 타입으로 바꿉니다.
- 비용은 Langfuse가 모델 이름과 토큰 사용량으로 계산합니다. 코드에 단가를 두지 않습니다.
- 프롬프트는 기존 `LangfusePromptProvider`로 읽기만 합니다. tracing 코드는 프롬프트를 만들거나 바꾸거나 등록하지 않습니다.

### 8.2 보내는 것과 보내지 않는 것

| 보냄 | 보내지 않음 |
|---|---|
| 관측 이름 (그래프 노드 이름, Runnable 이름), 시작·종료 시각 | 노드·모델의 입력과 출력 (State, 프롬프트를 채운 글, 모델 답) |
| 관측 종류와 수준(ERROR 여부), 오류 **타입** 이름 | 오류 **메시지**, 도구 오류 내용 |
| 모델 이름·파라미터, 토큰 사용량 | 지원자 이름·연락처·서류 원문, 근거 구절 |
| 트레이스 이름 (`job-matching.{use_case}`), 세션 ID = 배치 thread ID (`batch:{posting_id}:{batch_id}`), 태그 | 허용 목록 밖의 메타데이터, 다른 OpenTelemetry 계측의 span |
| 메타데이터 허용 목록: `use_case`, `posting_id`, `batch_id`, `langgraph_node`, `langgraph_step`, `ls_provider`, `ls_model_name`, `ls_model_type`, `is_langchain_root`, `prompt_name`, `prompt_version` | 지원서 ID (비식별 여부 미확정, §8.5) |

세 겹으로 막습니다. 하나가 빠져도 다음 단계가 막습니다.

1. `PrivateCallbackHandler`: 오류 메시지를 오류 타입으로 바꿉니다 (OTel span 상태 설명에도 같은 값이 들어갑니다).
2. SDK `mask` 훅(`scrub`): 관측을 만들 때 입력·출력을 버리고 허용 메타데이터만 남깁니다.
3. SDK `mask_otel_spans` 훅(`restrict_export`): 내보내기 직전에 허용 목록 밖의 속성을 모두 지웁니다.
   이 훅이 실패하면 SDK는 그 묶음을 보내지 않고 버립니다.

추가 조건:

- SDK는 마스킹 전에 입력 안의 base64 파일을 찾아 올리므로, tracing을 켤 때 `LANGFUSE_MEDIA_UPLOAD_ENABLED=false`가 필수입니다. 없으면 시작 단계에서 오류를 냅니다.
- SDK는 공개 키마다 처음 만든 클라이언트의 설정을 공유합니다. 그래서 프롬프트와 tracing은 `private_langfuse_client`로 만든 **하나의** 클라이언트를 써야 하고, `langfuse_run_tracer`는 보호 훅이 실제로 적용되었는지 확인한 뒤에만 tracer를 돌려줍니다.
- `LANGFUSE_DEBUG=true`는 SDK가 로컬 로그에 입력·출력을 찍을 수 있으므로 실제 지원자 데이터로 켜지 않습니다.

### 8.3 켜는 방법

`wiring.build_run_tracer(settings)`가 `JOB_MATCHING_TRACING_ENABLED`(기본 false)를 보고 tracer를 만들고, `evaluate run`·`resume`과 `python -m job_matching.serve`가 배치 유스케이스에 넘깁니다. 프롬프트 조회 클라이언트도 같은 `private_langfuse_client`로 만듭니다.

1. `.env`에 Langfuse 인증 정보(`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`)가 있는지 확인합니다. 값은 커밋하지 않습니다.
2. `LANGFUSE_MEDIA_UPLOAD_ENABLED=false`를 넣습니다.
3. `JOB_MATCHING_TRACING_ENABLED=true`를 넣습니다.
4. `LANGFUSE_TRACING_ENVIRONMENT=dev`처럼 환경을 구분합니다(선택).

### 8.4 DEV에서 확인하는 방법 (승인 후)

실제 Langfuse 호출은 사람의 명시적 승인 후에만 합니다.

1. DEV Langfuse 프로젝트와 합성(가짜) 지원서로만 배치를 한 번 실행합니다.
2. Langfuse UI의 Sessions에서 `batch:{posting_id}:{batch_id}` 세션을 열어, 노드별 관측과 소요 시간을 확인합니다.
3. generation 관측에 모델 이름, 토큰 사용량, Langfuse가 계산한 비용이 있는지 확인합니다.
4. 모든 관측의 Input·Output이 비어 있고, 오류 관측에는 오류 타입 이름만 있는지 확인합니다.
5. 메타데이터에 §8.2 허용 목록 밖의 키가 없는지 확인합니다.

오프라인 테스트(`backend/tests/unit/infrastructure/langfuse/test_tracing.py`,
`backend/tests/unit/application/graph/test_batch_tracing.py`)는 실제 SDK 클라이언트와 핸들러를
메모리 exporter에 연결해, 보내질 데이터에 가짜 지원자 이름·연락처·서류 문장·모델 답이 없는지 검사합니다.

### 8.5 미결정

- 활성화 환경변수 `JOB_MATCHING_TRACING_ENABLED`(기본 false)는 통합 PR에서 정했습니다. 팀 확인 필요
- 지원서 ID를 메타데이터로 보낼지 (ID가 비식별임이 확인되면 허용 목록에 추가)
- generation과 프롬프트 이름·버전 연결: 모델 호출 시 `prompt_name`·`prompt_version` 메타데이터를 넘기려면
  `application/graph/judges.py` 등 모델 호출부 변경이 필요합니다(담당자 합의 필요).
- 샘플링 비율(`LANGFUSE_SAMPLE_RATE`)과 운영 환경에서의 사용 여부
