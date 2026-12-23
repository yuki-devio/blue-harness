---
name: orca-workflow
description: 사용자가 Orca 오케스트레이션으로 Blue Harness 정책 변경이나 개발을 요청할 때 Orca 세션에 워크플로우 단계를 배정한다. Orca 코디네이터 또는 배정받은 워커에서 사용한다.
---

GitHub PR 생성·PR 링크 리뷰 요청은 [PR 리뷰 절차](../pr-review/SKILL.md)로 연결한다. 로컬 작업 중 리뷰는 기존 code-review 단계를 사용한다.

담당 이슈를 받으면 새 Run·Task 생성 전에 원래 워크스페이스에서 `workflow issue-context <이슈 URL>`로 기존 실행을 조회한다. 기존 로컬 실행이면 이 세션이 그 실행의 호스트가 된다. `workflow continue-issue <URL>`로 원래 실행기·작업 트리·커서에서 계속하고, 진행 중인 워커는 관찰하며 원래 승인 질문은 같은 Run으로 전달한다. 기존 Orca 실행이면 반환된 orca_run으로 설치 버전의 run-show와 task-list --run을 조회하고 권한이 확인된 세션에서 원래 Run에 연결한다. 저장된 이벤트만으로 워커 종료나 인수 권한을 판단하지 않는다. 신규 Run 등록 시에도 orca-run이 기존 실행을 반환하면 새 Dispatch 배정 전에 그 기록으로 돌아간다.

새 Orca 작업 또는 기존 Orca Run을 재개하는 경우 조정자는 Orca다. 한 단계에 Orca Dispatch와 로컬 워커를 중복 배정하지 않는다.

### 워커 탭에서 사용자가 새 일을 맡긴 경우

사용자가 현재 워커 탭에 직접 한 요청을 현재 이슈·배정과 대조한다. 현재 범위의 세부 지시는 그대로 수행한다. 다른 이슈 링크가 참고 자료로 등장한 것만으로 신규 작업을 시작하지 않는다. 현재 작업 중단·우선순위 변경은 원래 총괄에게 전달한다. 둘 중 어느 뜻인지 구분되지 않으면 한 번만 확인한다.

별개 작업을 시작하라는 요청이면 “이 작업은 별도 작업으로 판단했습니다. 담당 총괄에 전달하고 여기서는 현재 작업을 이어가겠습니다”라고 안내한다. 원래 워크스페이스의 설치된 blue.py로 다음 명령을 호출한다. 요청 전문은 표준 입력이나 안전하게 인용한 한 인자로 전달한다. source 값은 현재 Orca가 배정한 실제 ID다. 대상 저장소 이슈를 특정했으면 --issue-url, 워커의 격리된 checkout에서 실행하면 workflow --workspace와 --project에 원래 워크스페이스 및 대상 프로젝트를 지정한다. 이슈 번호가 없는 별도 업무도 지원한다.

```sh
python3 "$BLUE_RUNNER" workflow --workspace "$WORKSPACE" orca-forward \
  --source-run "$RUN" --source-task "$TASK" --source-dispatch "$DISPATCH" \
  --project "$PROJECT" --issue-url "$ISSUE_URL" --label "$SHORT_TITLE" --request "$USER_REQUEST"
```

opened는 새 총괄 탭을 열었다는 뜻이고 accepted는 그 탭이 요청을 접수한 상태다. sent는 기존 총괄 Run의 수신함에 전달한 상태다. 총괄은 status 유형으로 전달된 사용자 요청도 수신 루프에서 읽고 처리한 뒤 ack한다. 기존 로컬 실행 또는 여러 후보가 반환되면 해당 진행 상태와 위치를 안내한다. launch_unconfirmed 또는 sending이면 탭 목록·받은편지함에서 실제 결과를 확인하고 임의로 새 탭을 중복 생성하거나 완료를 보고하지 않는다. 탭이 실제 생성되지 않았거나 접수 전에 종료됐음을 확인했으면 원래 요청과 같은 인자에 --retry-launch를 붙여 동일한 인계 번호로 복구한다. 원래 워커는 이 요청 때문에 자신의 worker_done을 보내거나 원래 작업을 중단하지 않는다.

새 탭의 시작 프롬프트에 인계 번호가 있으면 설치된 blue.py의 `workflow orca-accept <인계 번호>`를 **새 탭에서** 실행한다. coordinate 결과로 받은 Run을 사용하고 “이 세션은 #5 배송 조회의 총괄입니다”처럼 담당 범위를 소개한다. 반환된 사용자 요청으로 아래의 Task 생성·실제 워커 배정·결과 감독을 수행한다. 기존 Run 재사용 결과이면 해당 Run에 연결하고 이 탭에서 추가로 Run을 만들지 않는다. 원래 개발 워크트리와 편집 파일이 겹치면 새 작업 워커의 구현은 독립 worktree에 배정한다.

### 완료된 탭 정리

기본 동작은 작업일지에 결과를 남기고 탭을 유지하는 것이다. “끝난 워커 탭만 닫아줘”라는 요청을 받은 총괄은 해당 Run의 task-list와 dispatch-show로 완료된 Task와 최종 결과 수신을 확인한다. 재배정됐거나 질문·승인·실행·상태 불명이면 유지한다. 사용자가 정리를 요청한 완료 워커에 한해 정확한 Dispatch ID로 `orca orchestration worker-stop --dispatch <ID> --json`을 실행하고 실제 종료 결과를 알린다. 해당 버전에서 종료된 Dispatch의 닫기를 지원하지 않으면 탭을 유지하고 수동으로 닫을 제목을 안내한다. 총괄이나 다른 Run의 창, worktree는 정리 대상에 포함하지 않는다.

### 총괄 탭과 워커 탭 이름

코디네이터는 새 Orca Run을 바인딩하거나 기존 Run을 인수·재개할 때 `workflow orca-run <Run ID> --event started --task "<요청>" --tab-label "<짧은 작업명>"`을 호출한다. 담당 이슈를 확인했으면 `--issue-url <URL>`도 전달한다. 탭에는 예를 들어 **[총괄] #6 상품 등록**으로 표시된다.

실제 워커 배정 직후와 기존 활성 Dispatch를 다시 연결할 때 started 알림에 `--run-id <Run ID> --dispatch <Dispatch ID> --orca-task-id <Task ID> --tab-label "<해당 워커가 맡은 작업명>"`을 항상 포함한다. 구현 워커는 --role에 frontend, backend, app 중 실제 배정된 담당 값을 사용한다. 동일 역할의 병렬 워커는 ‘사진 첨부’, ‘배송 옵션’처럼 각자 맡은 흐름으로 구분한다. 여러 이슈를 아우르는 Run에서는 개별 배정에 확인된 이슈 URL을 전달한다. 제목에는 사용자에게 공개할 짧은 업무명만 쓴다. 예시는 **[UI/UX 설계] #6 사진 첨부**, **[리뷰] #6 결제 검토**다. 제목 적용이 보류되면 기존 작업 배정과 인계를 계속한다. 개별 탭을 식별할 수 없는 경우 포커스된 탭을 임의로 바꾸지 않는다.

1. 이 컴퓨터에 설치된 Orca `orchestration` 스킬 및 CLI 버전에 맞는 가이드를 읽고 실제 runtime·Run·Task·Dispatch 상태를 확인한다. 현재 세션이 유효한 worker Dispatch라면 배정된 단계만 직접 수행하고 해당 Dispatch로 결과를 반환한다. 오케스트레이션 연결이 불가능하면 구체적인 오류를 보고한다.
2. 코디네이터는 업무 흐름을 정하고 이 스킬 기준 `../../scripts/blue.py workflow show <이름>`으로 단계와 조건을 읽는다. 예를 들어 “Orca 오케스트레이션으로 환불 정책 수정해줘”는 policy-change다. `policy-target --topic <실제 키>`로 원본 프로젝트를 확인한다.
3. Orca Run을 생성하거나 기존 Run에 바인딩한다. 실행할 각 단계에 `workflow brief <이름> --step <id> --host <현재 CLI>`를 사용한다. 정책 단계는 같은 `--topic`을 전달한다. 등록 서비스라면 같은 실제 Run ID와 사용자 요청을 --run-id, --task에 전달하고 graph_context, profile_scope를 인계한다. 새 워커의 CLI 호출에는 profile_scope의 home을 BLUE_HARNESS_HOME, 전체 profile_scope JSON을 BLUE_HARNESS_SCOPE로 전달해 같은 실행 범위를 유지한다. 결과의 역할, 스킬 본문, common_instructions, project_rules, runtime, working_directory와 사용자 요청, 분석자가 선별한 handoff(관련 파일·조건·검사), 직전 단계의 판단 및 필요한 근거 위치를 Orca Task spec에 전달한다. 별도 worktree에 있다면 `workflow --workspace <초기화한 폴더> brief ...`로 조회한다. 프로젝트의 정확한 기존 Orca worktree·폴더를 확인한다. 등록된 원본 경로를 소유 저장소 기준 상대 경로로 환산해 워커의 실제 worktree 안에서 같은 파일을 가리키는지 확인한다. 새 작업 트리는 사용자가 원하거나 실제 충돌로 분리가 필요할 때만 만든다.
4. 설치된 가이드에 따라 `orchestration task-create`로 의존 작업을 기록하고 `orchestration worker-start`로 해당 task에 선택된 claude 또는 codex 세션을 배정한다. 이미 유효한 Dispatch가 있으면 먼저 상태를 확인한다. `task-list`와 `dispatch-show`에서 실제 배정을 확인하고 Orca의 완료·질문·에스컬레이션을 기다린다. 실제 Dispatch 생성과 완료를 확인할 때 각각 같은 워크스페이스에서 `workflow announce <흐름> --step <단계> --run-id <실제 Run ID> --dispatch <실제 Dispatch ID> --runtime <실제 CLI> --event started|completed`를 호출한다. 대기·실패는 waiting·failed를 쓴다. 이 명령은 워크스페이스 실행 기록에 실제 Dispatch 전환을 저장하고 터미널 및 설정된 macOS 알림에 표시한다. 시작 보고에 실제 워커의 절대 경로를 `--worker-directory`로 전달한다. 워커가 작업 중간에 알려온 사실은 같은 Run·Dispatch로 `--event progress --message <짧은 진행 내용>`을 기록한다. 원본 폴더나 예정한 작업을 관찰된 워커 경로·진척으로 대신 기입하지 않는다. 종료 시 결과 요약을 --message로 전달한다. 조건부 설계·계획 단계는 영향 분석의 결과로 활성화한다.
5. 워커는 현재 단계의 산출물, 검증 결과, 차단 원인을 Orca 계약에 따라 전달한다. 승인 대기는 Orca의 질문·결정 흐름을 사용하고 확인된 결정으로 같은 Run을 계속한다. 리뷰에서 수정 요청이 나오면 해당 단계로 되돌리고 다시 검토한다. 코디네이터는 종료 시 Run, 실제 수행 단계와 결과를 사용자에게 보고한다.

GitHub 게시 요청은 단독이면 issue-create, 다른 흐름이면 issue-draft 다음의 issue-publish로 처리한다. 해당 두 단계가 정의에 없는 흐름은 마지막에 issue-create의 두 단계를 이어 붙이고 현재 흐름 이름으로 brief를 조회해 그 흐름의 프로젝트 규칙을 적용한다. 게시 의사는 사용자의 요청에서 확인한다. 초안만 요청하면 게시 단계를 생략한다. 코디네이터는 --project 또는 --topic과 필요한 --issue-project로 brief를 조회하고 issue_format을 초안 워커에게 전달한다. 워커는 fields와 검토 결과를 반환한다. action이 github-create인 단계는 코디네이터가 직접 실행한다. 초기화 워크스페이스에서 `workflow publish-issue --run-id <실제 Run ID> --project <brief의 issue_project> --request-id <원래-Run-ID와-논리적-이슈-ID> --fields-file <fields만 담은 JSON 파일>`을 호출한다. 외부 worktree에서는 workflow 뒤에 --workspace <상위 폴더>를 지정한다. 재배정 때도 같은 요청 ID를 사용하고 명령이 반환한 번호·URL을 원래 Run에 기록한다.

프로젝트 규칙이 있는 단계는 해당 brief의 project_rules를 그대로 Task에 전달한다. 워커는 지침과 템플릿을 적용하고 성공 응답의 report에 required_fields 근거를 담는다. 필수 항목이 있으면 코디네이터가 저장한 원래 brief와 워커 결과로 `workflow` 하위 명령 대신 `python3 "<blue.py>" rules check --brief <brief.json> --result <result.json>`을 실행한다. 누락이면 같은 워커에 보완을 요청하고, 통과하면 report를 다음 단계와 완료 보고에 인계한다.

세션에 실제 배정과 종료를 표시하고 `workflow journal orca:<실제 Run ID>`로 확인한 워크플로우·단계·역할·스킬·실행기와 결과를 보고한다.

구현 중 정책 결정을 받으면 원래 개발 Task를 결정 대기로 두고 같은 Run에 정책 원본 키와 사용자의 승인 내용을 기록한다. policy-change의 impact, policy, 필요한 design·plan, acceptance, review 단계를 등록한 원본 소유 프로젝트에서 수행한다. 기존 작업 이슈가 연결되어 있으면 승인 내용·변경 원본·재구현 범위를 해당 이슈 댓글로 남긴다. 재시도에는 같은 Run과 결정 식별자의 기존 댓글을 확인한다. 정책 리뷰 완료와 이슈 댓글 URL을 원래 개발 Task의 입력으로 연결한다. 원래 구현 워크트리에서 developer를 다시 배정하고 reviewer·QA를 거친다. 진행 중인 PR·이슈 본문을 사용자의 승인으로 간주하지 않는다.

개발자가 인계를 따라갈 수 있게 같은 Run의 announce --message에 대기 사유, 사용자 승인 내용, 정책 수정·리뷰 결과와 개발 워커에게 넘긴 내용을 해당 시점에 기록한다. 실제로 남긴 기존 이슈 댓글이나 변경한 라벨은 `workflow issue-event orca:<Run ID> --issue-url <작업 이슈 URL>`에 --comment-id 또는 --label-event-id를 붙여 연결한다. 라벨 이벤트 ID는 해당 이슈의 GitHub events에서 작업자·시각·라벨을 대조해 선택한다. 코디네이터가 완료를 보고할 때 `workflow journal orca:<Run ID> --save`가 반환한 Markdown 경로도 전달한다.

대시보드와 작업일지에 실행 관계를 남길 때는 Run을 실제로 생성·연결한 뒤 `workflow orca-run <Run ID> --event started --task <요청>`을 호출하고, 실제 Run 종료·대기 시 같은 ID로 completed·failed·waiting을 기록한다. Run이 담당하는 GitHub 이슈가 확인되면 orca-run에 `--issue-url <이슈 URL>`을 전달한다. 작업 이력은 이 번호로 검색한다. 라우터 Dispatch를 사용했으면 `workflow announce auto --step route`로 시작과 선택 결과를 보고한다. 그 판단으로 배정한 워커에는 --parent-dispatch <라우터 Dispatch ID>를 전달한다. 정책 결정을 요청한 워커에서 분기한 경우에는 해당 워커의 Dispatch를 부모로 연결한다. 승인된 정책을 받아 구현을 다시 시작한 워커에는 --policy-decision <실제 전달한 내용>과 확인한 --issue-url을 함께 보낸다. 각 announce에는 해당 Run·Dispatch·실행기를 그대로 사용한다.

여러 이슈를 함께 맡으면 독립적인 수정 범위와 선행 계약을 확인해 작업별 워크트리와 Dispatch를 배정한다. 공용 개발 서버, 테스트 계정 또는 콜백 주소가 겹치는 QA는 코디네이터가 앞 배정의 종료를 확인한 뒤 다음 배정을 연다. PR별로 환경과 데이터가 분리되면 QA도 동시에 배정할 수 있다.

긴 요청을 기록할 때는 첫 줄에 대상과 변경 동작을 한 문장으로 적고 빈 줄 아래에 요청 전문과 인수 조건을 전달한다. GitHub 이슈에 제목이 있으면 첫 줄에 이슈 번호와 원래 제목을 함께 쓴다.

사람에게 정책이나 승인을 요청한 시점에는 orca-run과 해당 announce에 `--event approval_required`를 사용한다. announce의 --message에 선택할 내용과 영향을 넣고, 답이 올 때까지 후속 수정 배정을 보류한다. 승인된 기준 안에서 리뷰 결과를 개발 워커에 돌려보냈으면 리뷰 Dispatch에는 `--event auto_rework --message "<수정 사유>"`, 다음 개발 Dispatch에는 started를 기록한다. 환경·자원 대기는 waiting을 사용한다.

단독 ui-review 요청은 ui_review=true로 시작한다. 구현 전 점검에서 ui_change와 preapproved_rules를 확인한다. 승인된 표현 변경은 workflow visual-baseline --run-id ID --project 경로 --rule-id 규칙 --screen 화면 --file 소스 --check 검사항목으로 기준을 고정한다. 구현 후 QA가 workflow visual-publish로 같은 Run·프로젝트·이슈·작업 트리의 실제 전후 화면을 등록한다. 그 외 UI 변경은 feature·discovery에서 ui-flow를 먼저 수행하고 ui-preview를 실제 작업 소스를 읽는 별도 시안 폴더에 배정한다. ui-ux-review 절차로 생성한 HTML의 경로와 revision을 사용자에게 보여준다. ui-approval에서 실제 사람이 그 판을 승인할 때까지 화면에 의존하는 구현 Dispatch를 보류한다. 수정 의견은 새 시안 Dispatch로 보내고 새 판으로 다시 묻는다. 승인한 경로·revision·상태 ID를 개발·QA Task에 전달한다.

### Figma에서 UI 흐름을 배정할 때

코디네이터는 ui-preview의 brief와 ui-ux-review 스킬로 서비스 작업 파일의 이슈 섹션을 재사용한다. 참여 워커 모두 해당 파일에 쓰기 가능한 Figma 원격 MCP 연결이 필요하다. 같은 Run에서 별도 시안 판을 만들 때마다 고유 폴더를 사용한다.

1. 시안 담당자가 기존 화면과 screens.json, 실제 figma 노드 정보, figma_flows JSON을 준비한다. 코디네이터가 `workflow ui-figma-prepare --project <프로젝트> --run-id <Orca ID> --directory <판 폴더> --plan <결과 JSON> --issue-url <URL>`을 실행한다. 이슈 없는 요청에서는 --issue-url을 생략한다. 작업 섹션이 브라우저에 열리고 결과에는 워커별 프레임 링크가 있다.
2. 독립 흐름별 Task·Dispatch를 배정한다. 각 워커는 지정된 노드만 편집한 뒤 download_assets로 실제 PNG를 판 폴더의 workers/<흐름 ID>/<상태 ID>.png에 저장하고, 같은 폴더의 exports.json에 상태 ID → 실제 Figma 노드 ID를 기록한다. integration이 있으면 독립 작업 종료 후 workers/integration에 같은 절차로 결과를 저장한다.
3. `workflow ui-figma-finish --directory <판 폴더>`로 모든 내보내기와 크기를 확인한다. 아래의 ui-import·독립 검증·판별 사용자 승인 절차를 따른다. 지정한 파일이 없으면 소스 기반 HTML을 사용하고 해당 서비스 파일의 연결 위치를 안내한다.

### 명시적으로 Pen을 선택한 경우

1. 시안 담당자가 원본 화면을 한 번 확보하고 새 판 폴더에 `screens.json`을 준비한다. 독립적으로 편집할 흐름이 둘 이상이면 반환하는 `pen_flows`에 흐름별 `id`, 할 일 `task`, 담당 상태 ID `states`를 기록한다. 두 흐름이 결합된 최종 상태가 있으면 manifest의 `pen_integration`에 `task`와 `states`로 지정한다. 한 가지 표현 변경이나 단일 흐름은 기존 HTML 시안 절차로 진행한다.
2. 코디네이터가 `workflow ui-pen-prepare --directory <판 폴더> --plan <설계 결과 JSON>`을 실행한다. 반환된 같은 캔버스의 절대 경로, 해당 워커가 맡은 상태·프레임 ID, 원본 캡처 위치, 스타일 가이드, 고정한 공통 계약을 각 Task에 전달한다. 각 Dispatch는 자기 Claude Code·Codex에서 연결된 Pen MCP로 지정된 프레임 안만 편집하고 실제 작업 결과를 Orca에 반환한다. 코디네이터가 기존 Run에 흐름별 Task를 함께 배정하고 각 시작·완료와 부모 Dispatch를 기록한다. 같은 배정을 로컬 workflow로 다시 시작하지 않는다. 워커가 가져오는 폰트·이미지 등 추가 자료는 판 폴더의 `pen-assets/<흐름 ID>/` 아래 두고 캔버스에서 상대 경로로 참조한다. 배정 전에 Pen 연결을 사용할 수 없으면 담당자가 HTML 경로로 진행한다. 진행 중 연결이 끊어지면 편집본을 보존하고 재연결해 해당 배정을 이어간다.
3. 각 독립 Dispatch의 성공을 확인한 후 `integration`이 있으면 설계 담당자에게 지정된 합성 프레임을 배정한다. 공통 버튼 상태와 경계 전이처럼 두 흐름이 만나는 동작을 확인한다. 실패·미완료가 있으면 같은 판과 해당 Task에서 이어간다.
4. 모든 지정 프레임이 완성되면 코디네이터가 `workflow ui-pen-finish --directory <판 폴더>`로 실제 캔버스의 PNG를 비교서에 연결한다. 아래 `ui-import`로 한 번 등록하고, 통합본에 대해 독립 검증과 사용자 승인을 진행한다. 여러 Dispatch가 성공한 것만으로 승인하거나 팀 원본을 수정하지 않는다.

Orca의 각 판은 workflow ui-import --run-id <Orca ID> --source <실제 프로젝트> --directory <판 폴더> --issue-url <담당 이슈 URL>로 하네스 로컬 DB와 HTML 보관소에 등록한다. 이슈가 없는 요청은 --issue-url을 생략한다. interaction 판은 매번 --review-level interaction을 지정하고 전체 플랫폼 검토 요청은 --surface-mode all을 전달한다. 실제 승인 후 같은 명령에 --approved-revision <검토한 SHA-256>을 추가한다. 관련 기존 팀 시안이 있으면 ui-sync-choice에서 정확한 경로를 제시하고 동의 후 workflow design-stage orca:<ID> --revision <SHA> --target <경로>에서 반환한 작업 사본에만 ui-sync를 배정한다. design-propose와 design-review를 차례로 실행해 원본 파일 차이를 사람이 검토한다. 대상이 없거나 건너뛰기를 선택하면 이 배정을 생략한다.

ui-preview와 ui-approval 사이에 **ui-design-review**를 별도 읽기 전용 Dispatch로 배정한다. 설계자와 다른 워커가 현재 시안 revision·상태 ID와 brief의 style_guide를 받아 ui-ux-validation을 수행한다. rework면 해당 findings를 설계자에게 전달해 새 판부터 반복한다. ok를 받은 판만 승인 질문으로 넘긴다. 검증 워커의 결과 JSON을 보관하고 승인 등록 시 --validation-file로 전달한다.

정기점검은 workflow health check의 결과를 audit 워커에 전달한다. 일반 작업도 조정자가 로컬 workflow health list의 해당 프로젝트 미결 제안을 개발자에게 알린다. Orca 배정의 과거 보고서는 Run·Task·Dispatch ID로 남기고 현재 단계에서 필요한 결과와 명시적 결정만 전달한다.

구현 전 점검 brief에는 --issue-url로 원본 라벨을 확인하고, 이번 명시적 담당 범위를 우선한다. 역할이 여러 개인 이슈에서 이번 담당 범위가 불명확하면 질문한다. 확정된 계약·분리된 파일·독립 검증이 있는 작업은 같은 역할 안에서도 Task를 나누고 한 번에 최대 세 개를 배정한다. 백엔드는 화면 결정과 독립적일 때 검토 중 시작할 수 있다. 한 워커가 결정이나 차단을 보고하면 다른 독립 작업의 종료를 기다리지 말고 해당 원인·질문을 처리한다. UI 승인 후 웹·앱을 시작하고 각 구현 brief에 --role backend/frontend/app 중 실제 담당을 지정한다. 전체 합류 후 통합 리뷰·QA를 배정한다. 버그와 회귀 비교는 실제 Dispatch 도구 출력에서 수정 전후 같은 입력과 명령의 관찰값을 확인하고 보고서를 인계한다.

버그 재현·회귀 기준 검사와 해당 QA를 완료 보고할 때 현재 Dispatch의 실제 Codex JSONL 또는 Claude stream-json 파일을 `announce ... --trace-file <경로>`로 전달한다. CLI가 comparisons와 실제 명령 출력을 대조하고 같은 Run의 작업 보고서 HTML을 등록한다. 외부 실행기가 호환되는 실행 기록을 제공하지 않으면 대기로 남기고 필요한 근거를 알린다.

등록 서비스의 분석 단계에서는 brief의 graph_context.discovery, impact_contract와 procedure를 전달한다. 이후 설계·구현·리뷰·QA 단계에는 impact_contract 및 graph_reference를 전달해 앞선 분석 근거와 검사 항목을 이어서 확인한다. 각 단계의 결과 JSON에 영향 평가와 검증 결과를 포함하고 --result-file로 announce에 전달한다. 워커가 graph_candidate를 반환하면 기존 announce의 --project와 --result-file로 전달해 원문 근거 검증 및 후보 저장을 수행하고 graph_analysis의 판정과 revision을 후속 단계에 인계한다. 후보 판은 graph evidence 및 graph validate --candidate로 검토하고 승인 전에는 현재 그래프에 합치지 않는다.

각 워커에게 brief의 verified_antipatterns와 feedback_to_check를 전달한다. 실제 Dispatch의 회고 결과는 announce에 소유 --project와 --result-file <워커 결과 JSON>을 함께 지정한다. 재작업은 --project와 auto_rework로 관찰 사유를 기록한다. 사용자 피드백은 workflow feedback orca:<Run ID> --project <프로젝트> --role <적용 역할> --note "<의견>"으로 남기고 workflow retrospective로 원문을 확인한다.

시안 검증 Dispatch에 ui-import가 반환한 review_scope를 전달한다. 상태별 직접 검증이 끝나면 같은 판에 --validation-file로 ok 또는 rework 결과를 먼저 등록한다. 다음 수정판을 처음 등록할 때 하네스가 같은 Run의 직전 검증 근거를 대조한다. 실제 사용자 승인 등록은 기존 --approved-revision 절차를 따른다.

UI 관련 Dispatch를 배정하기 전과 실제 구현·QA 직전에 workflow ui-source --project <프로젝트> --source <작업 트리> --screen <화면 ID>를 실행한다. 원격 화면 코드가 앞섰으면 해당 파일과 커밋을 알리고 동기화를 기다린다. pending_design의 화면은 현재 제품 코드로 캡처하고 보존할 기존 동작을 수정 전·후 동일 입력으로 재검사한다.
