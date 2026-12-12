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
