---
name: deliver
description: Blue Harness로 자연어 업무를 분류하고 기획·구현·설계·버그·리뷰·QA의 로컬 워크플로우를 실행한다.
---

이 파일 기준 `../../scripts/blue.py`의 설치 경로를 찾는다. 현재 작업의 프로젝트·에이전트 관례를 확인한다. 여러 프로젝트가 있으면 프로젝트 목록에서 요청에 해당하는 소유 경로를 선택하고 `--project`로 지정한다. 여러 프로젝트 중 소유자를 결정할 근거가 없으면 확인한다.

사용자가 이 작업을 Orca 오케스트레이션으로 요청했거나 현재 유효한 Orca Dispatch가 있으면 [Orca 워크플로우](../orca-workflow/SKILL.md)를 적용한다. 이때 `workflow show <흐름>`와 `workflow brief <흐름> --step <단계>`를 사용한다. Orca 조정자가 실제 Task·Dispatch와 승인 대기를 관리하고 워커는 배정된 단계만 직접 수행한다.

로컬 모드에서는 `workflow start auto --host <claude 또는 codex> --task <요청>`을 실행한다. 사용자가 업무 흐름을 이미 정했으면 auto 자리에 해당 이름을 쓴다. 정책 관련 업무는 [policy](../policy/SKILL.md)로 등록된 주제를 찾는다. 요청은 안전하게 하나의 인자로 전달한다. 실행 결과의 ID와 상태를 보고한다. waiting이면 마지막 질문·재개 조건을 사용자에게 전달하고 실제 답을 받은 뒤 `workflow resume <ID> --answer <답>`을 사용한다. 정책 선택 승인에는 사용자가 확정한 답변과 --approve를 함께 전달한다. 철회하면 workflow cancel을 사용한다. 진행 상태와 최종 작업 근거는 `workflow status <ID>`에서 확인한다.

“이슈 만들어 줘”는 단독 issue-create 흐름이다. 다른 작업 결과까지 GitHub 이슈로 등록하라고 하면 로컬 시작 명령에 --publish-issue를 추가한다. 정책·기획 담당 프로젝트와 이슈 담당 프로젝트가 다르면 --issue-project로 게시할 프로젝트를 지정한다. 이슈를 조회하거나 초안만 요청한 경우 게시 플래그를 생략한다.

“앞으로 이 팀의 작업 방식이나 산출물 형식을 바꿔 줘”는 [setup](../setup/SKILL.md)으로 연결한다. 실행 단계에 전달된 project_rules의 지침·양식으로 작업하고, 인계받은 report는 리뷰와 QA의 근거로 사용한다.
