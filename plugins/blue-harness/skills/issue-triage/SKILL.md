---
name: issue-triage
description: 인증된 GitHub 사용자의 담당 이슈를 읽고 프로젝트·개인 설정의 실제 분류 기준에 따라 구현 범위와 근거를 정리한다.
---

세션에서는 workflow start issue-triage --project <대상> --task "<요청>"으로 실행한다. 배정된 planner는 대상 프로젝트의 등록 저장소 또는 Git 원격과 gh 인증 사용자를 확인한다. 저장소 단위 요청이면 gh api user --jq .login으로 확인한 계정을 사용해 gh api --method GET --paginate repos/OWNER/REPO/issues -f state=open -f assignee=LOGIN으로 조회한다. pull_request 필드가 있는 항목은 제외한다. 목록에서는 번호·제목·URL·라벨·마일스톤과 기준에 필요한 본문 섹션만 추출한다. 특정 GitHub Projects 보드로 한정한 요청이면 그 보드의 실제 항목·사용자 정의 필드를 읽고 담당 이슈와 대조한다. 조회 권한이나 페이지가 누락됐으면 그 범위를 보고한다.

이번 요청의 기준과 project_rules에 지정된 분류명·기준을 적용한다. “1차·2차”의 의미, 라벨명이나 우선순위를 임의로 정하지 않는다. 이슈 한 건에 여러 구현 범위가 있으면 본문 체크리스트·섹션 단위로 나눠 같은 번호에 연결한다. 근거가 불충분한 범위는 미분류와 이유를 표시한다. 결과는 담당 이슈 링크, 구현 범위, 분류, 근거 순으로 요약한다. 읽기·분류 요청만으로 구현, 라벨 변경, 원격 게시를 시작하지 않는다.
