# Lab

프로젝트의 조사, 기획, 설계 및 검증 자료를 관리합니다.

## 폴더 구성

| 폴더 | 관리 대상 |
|---|---|
| docs/ | 기획, 회의록, 아키텍처, 스키마, 평가 기준 |
| research/ | 기업, 조직문화, JD, 인터뷰 등 조사자료 |

기술적 실험이 필요한 경우 experiments/를 추가할 수 있습니다.

## 문서 관리

- Markdown 형식을 기본으로 사용합니다.
- 파일명은 kebab-case로 작성합니다.
- 회의록은 YYYY-MM-DD-topic.md 형식을 사용합니다.
- 개인 조사 원본은 작성자 동의 없이 임의로 병합하지 않습니다.
- 조사자료에는 출처 및 조사일을 기록합니다.
- 사실, 추론, 제안을 구분합니다.

## 파일명 예시

- docs/2026-12-09-meeting.md
- docs/architecture.md
- docs/candidate-schema.md
- docs/evaluation-criteria.md
- research/toss-culture.md
- research/toss-ai-engineer-jd.md

## 자료 구분

Lab에서는 조사자료와 설계 근거를 관리합니다.
실제 서비스 구현 코드는 backend/에서 관리합니다.
공개할 수 없는 자료는 internal/ submodule(Private Docs)에 둡니다.

## 작업 브랜치

권장 접두사: lab/* (필수 아님)

브랜치 이름에 따른 변경 가능 폴더 제한은 없습니다.

예: lab/research-toss, lab/design-schema

[전체 협업 가이드](../CONTRIBUTING.md)
