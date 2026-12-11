---
name: deliver
description: Blue Harness로 자연어 업무를 분류하고 기획·구현·설계·버그·리뷰·QA의 로컬 워크플로우를 실행한다.
---

GitHub PR 생성·PR 링크 리뷰 요청은 [PR 리뷰 절차](../pr-review/SKILL.md)로 연결한다. 로컬 작업 중 리뷰는 기존 code-review 단계를 사용한다.

이 파일 기준 `../../scripts/blue.py`의 설치 경로를 찾는다. 현재 작업의 프로젝트·에이전트 관례를 확인한다. 여러 프로젝트가 있으면 프로젝트 목록에서 요청에 해당하는 소유 경로를 선택하고 `--project`로 지정한다. 여러 프로젝트 중 소유자를 결정할 근거가 없으면 확인한다.

사용자가 이 작업을 Orca 오케스트레이션으로 요청했거나 현재 유효한 Orca Dispatch가 있으면 [Orca 워크플로우](../orca-workflow/SKILL.md)를 적용한다. 이때 `workflow show <흐름>`와 `workflow brief <흐름> --step <단계>`를 사용한다. Orca 조정자가 실제 Task·Dispatch와 승인 대기를 관리하고 워커는 배정된 단계만 직접 수행한다.

로컬 모드에서는 `workflow start auto --host <claude 또는 codex> --task <요청>`을 실행한다. 사용자가 업무 흐름을 이미 정했으면 auto 자리에 해당 이름을 쓴다. 정책 관련 업무는 [policy](../policy/SKILL.md)로 등록된 주제를 찾는다. 요청은 안전하게 하나의 인자로 전달한다. 실행 결과의 ID와 상태를 보고한다. waiting이면 마지막 질문·재개 조건을 사용자에게 전달하고 실제 답을 받은 뒤 `workflow resume <ID> --answer <답>`을 사용한다. 정책 선택 승인에는 사용자가 확정한 답변과 --approve를 함께 전달한다. 철회하면 workflow cancel을 사용한다. 진행 상태와 최종 작업 근거는 `workflow status <ID>`에서 확인한다.

“이슈 만들어 줘”는 단독 issue-create 흐름이다. 다른 작업 결과까지 GitHub 이슈로 등록하라고 하면 로컬 시작 명령에 --publish-issue를 추가한다. 정책·기획 담당 프로젝트와 이슈 담당 프로젝트가 다르면 --issue-project로 게시할 프로젝트를 지정한다. 이슈를 조회하거나 초안만 요청한 경우 게시 플래그를 생략한다.

“앞으로 이 팀의 작업 방식이나 산출물 형식을 바꿔 줘”는 [setup](../setup/SKILL.md)으로 연결한다. 실행 단계에 전달된 project_rules의 지침·양식으로 작업하고, 인계받은 report는 리뷰와 QA의 근거로 사용한다.

세션에서 실행할 때 먼저 요청한 워크플로우(자동이면 분류 예정)를 사용자에게 한 줄로 표시한다. 호스트가 장시간 명령을 백그라운드에서 관찰할 수 있으면 실제 단계 전환을 사용자에게 중계한다. 요청 전에는 계획으로, 기록된 전환만 실행 사실로 표현한다. 시작·재개 명령이 반환되면 같은 ID로 `workflow journal <ID>`을 읽고 실제 단계, 역할, 스킬, 실행기와 완료·대기·실패 결과를 짧게 보고한다. 실시간 관찰이 필요하면 [실행 기록](../activity/SKILL.md)의 관찰 명령을 실제 경로로 안내한다.

작업 대상이 확인된 기존 GitHub 이슈이면 start에 --issue-url <이슈 URL>을 전달한다. 구현·버그 수정 중 정책 결정을 승인받으면 같은 실행에 resume --approve --answer <결정>을 전달한다. 워커가 정책 변경으로 분류한 경우 정책 원본·리뷰·작업 이슈 댓글 이후 구현 흐름으로 자동 복귀한다. 구버전 워커가 일반 decision으로 반환했어도 정책 변경임이 확인되면 resume에 --policy-change --topic <등록 키>를 붙인다. 구현·리뷰·QA를 다시 확인하고 결과를 보고한다.

여러 독립 이슈를 병렬로 요청하면 수정 경로·정책·선행 계약을 확인하고 이슈별로 workflow start에 --worktree를 지정한다. 공용 개발 서버를 쓰는 Run에는 동일한 --qa-resource 이름을 전달한다. 각 Run ID로 진행과 결정 대기를 추적한다. 한 이슈 안에서 구현·리뷰·QA는 기존 단계 순서를 따른다.
