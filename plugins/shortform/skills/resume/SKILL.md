---
name: resume
description: 숏폼 편집을 이어가거나 이전 릴스·쇼츠 시안을 비교하고 복원한다. Use for resuming a Shortform video project.
---

# 이어하기

플러그인 결함이나 기능 제안은 [자동 등록 절차](../edit/reporting.md)에 따라 처리한다. 일반 편집 지시는 신고하지 않는다. 이슈 설정이나 피드백만 요청하면 영상 없이 처리한다.

작업공간의 .shortform 아래 status.json을 찾는다. 여러 작업 중 대화로 특정할 수 없다면 원본 파일명과 마지막 시안으로 선택지를 준다.

[편집 절차](../edit/SKILL.md)의 스크립트로 해당 작업 폴더에서 status를 실행한다. latest는 마지막 시안, cut은 승인한 컷 묶음, final은 출력 승인을 받은 시사본이다. 최신 편집안과 versions 내 시안이 다르면 미리보기에 반영되지 않은 수정이 있다고 안내한다. 사용자에게는 파일명, 현재 단계, 마지막 영상 링크와 다음 결정만 표시한다.

비교 요청은 기존 preview.mp4를 재사용한다. 복원 요청은 현재 edit.json을 별도 백업한 뒤 restore 버전명으로 수행한다. 복원 후 컷 승인이 남아 있으면 review, 없으면 draft로 돌아간다. 복원이나 작업 재개 자체를 승인으로 해석하지 않는다.
