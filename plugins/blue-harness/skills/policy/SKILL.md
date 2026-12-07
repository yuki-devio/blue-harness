---
name: policy
description: 제품·운영 정책 변경 요청을 Blue Harness의 정책 워크플로우로 보내 소유 프로젝트에서 분석·변경·리뷰한다.
---

현재 폴더부터 상위로 가장 가까운 `.blue-harness/workspace.json`을 찾는다. 없는 경우 공통 폴더에서 [init](../init/SKILL.md)을 수행한다. ownership.json에서 요청 주제 키를 확인한다. 새 정책이나 복수 후보는 원본 근거를 확인하고 미확정 결정을 사용자에게 묻는다.

이 파일 기준 `../../scripts/blue.py`로 `policy-target --topic <키>`를 실행한다. 등록된 원본, 항목·섹션, 관련 문서와 팀의 작성 관례를 확인한다. Orca Dispatch 안이라면 배정된 단계만 직접 처리한다. 사용자가 Orca 오케스트레이션을 요청하면 [Orca 워크플로우](../orca-workflow/SKILL.md)를 적용한다. Orca가 조정자라면 `workflow brief policy-change --step impact --topic <키>`처럼 지침을 꺼내 Orca가 단계별 워커를 배정하게 한다.

로컬 조정에서는 `workflow start policy-change --topic <키> --host <현재 CLI> --task <요청>`을 실행한다. 역할별 실행기 설정을 따른다. waiting이면 실행 ID와 결정·재개 조건을 반환한다. 사용자가 실제로 승인한 결정은 같은 ID에 `workflow resume <ID> --answer <결정> --approve`로 기록한다. 거절이면 cancel로 종료한다. 결과는 `workflow status <ID>`에서 확인해 변경 위치, 근거, 후속 이슈 초안을 보고한다. 여러 원본이면 주제별로 목적지를 확인한다.

사용자가 결과를 GitHub 이슈로 만들어 달라고 한 경우 시작 명령에 --publish-issue를 붙인다. 이슈를 추적하는 프로젝트가 원본 소유자와 다르면 --issue-project로 선택한다. 완료 보고에 생성된 번호와 URL을 포함한다.

세션에서 실행할 때 먼저 요청한 워크플로우(자동이면 분류 예정)를 사용자에게 한 줄로 표시한다. 호스트가 장시간 명령을 백그라운드에서 관찰할 수 있으면 실제 단계 전환을 사용자에게 중계한다. 요청 전에는 계획으로, 기록된 전환만 실행 사실로 표현한다. 시작·재개 명령이 반환되면 같은 ID로 `workflow journal <ID>`을 읽고 실제 단계, 역할, 스킬, 실행기와 완료·대기·실패 결과를 짧게 보고한다. 실시간 관찰이 필요하면 [실행 기록](../activity/SKILL.md)의 관찰 명령을 실제 경로로 안내한다.
