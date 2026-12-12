---
name: orchestrate
description: Blue Harness 세션에서 새 요청, 기존 실행의 후속 지시·정책 결정, 진행 조회를 구분하고 로컬 또는 Orca 조정 경로를 선택한다.
---

현재 사용자 세션이 조정자다. 요청마다 메시지가 이어지는 실행·이슈와 사용자가 원하는 결과를 먼저 확인한다. 일반 질문에는 직접 답한다. 상태·이력 조회는 activity, 기존 실행에 대한 추가 근거나 결정은 그 실행 ID의 현재 대기 사유를 확인해 재개한다. 어떤 실행에 대한 답인지 모호하면 대상만 확인한다. 이미 배정받은 CLI 워커나 실제 Orca Dispatch는 자기 단계의 작업·질문·결과를 상위 조정자에 돌려준다.

새 업무에서 사용자가 흐름을 지정했거나 정책 편집, PR 생성·PR 리뷰, 단일 역할 호출처럼 목적이 분명하면 해당 policy, pr-review, route 또는 deliver 스킬로 바로 연결한다. 분류가 필요한 새 로컬 업무만 deliver의 `workflow start auto`에서 router에 맡긴다. 하나의 결정 답변으로 별도의 신규 구현 실행을 열지 않는다. 특정 PR의 리뷰를 명시하면 pr-review 스킬의 리뷰 경로로 배정한다. PR 생성은 같은 스킬의 생성 요약 경로를 사용한다. 작업 자료로 첨부한 PR 링크는 해당 작업의 참고 자료로 전달한다.

Orca 관리 터미널에서 사용자가 Blue Harness에 새 업무의 작업 분배를 맡기면 설치된 Orca 가이드로 현재 세션의 연결을 확인하고 Orca 코디네이터 경로를 사용한다. 현재 세션이 이미 워커 Dispatch이면 그 배정만 수행한다. 사용자가 로컬 실행을 지정했거나 같은 이슈의 기존 로컬 Run을 재개할 때는 해당 로컬 경로를 유지한다.

사용자가 Orca를 지정했거나 현재 Orca Run에서 조정 중이면 설치된 orchestration 스킬과 orca-workflow를 사용한다. Run 연결과 워커 배정 때 orca-workflow의 탭 이름 절차를 적용한다. 실제 Run·Task·Dispatch 관계로 단계를 연결한다. 구현을 막는 정책 결정은 원래 Run에 기록하고 정책 영향 분석·원본 수정·관련 명세·리뷰, 연결된 기존 이슈의 결정 댓글, 개발 에이전트 재작업·코드 리뷰·QA 순서로 배정한다. 정책·이슈 단계가 실패하면 그 단계에서 이어 간다.

로컬에서는 기존 작업 이슈를 `workflow start ... --issue-url <확인한 이슈 URL>`로 연결한다. 정책 변경 승인에는 같은 ID에 `workflow resume <ID> --approve --policy-change --topic <등록 키> --answer <승인된 결정>`을 호출한다. 이슈를 나중에 확인했으면 같은 resume에 --issue-url을 전달한다. 단순 구현 선택은 --policy-change 없이 기존 대기 단계로 전달한다. 모호한 새 정책·소유 원본은 사용자 결정으로 남긴다.

사용자가 두 이슈의 관계를 알려주거나 이슈 원본에서 직접 관계를 확인하면 워크스페이스에 기록한다. 상위·하위는 `workflow issue-link <상위 URL> subissue <하위 URL>`, 관련 이슈는 `workflow issue-link <URL> related <URL>`을 사용한다. 요청 본문의 단순 번호 언급만으로 관계를 추정하지 않는다.

실행이 사람 승인을 기다리면 결정할 내용과 실행 ID를 사용자에게 전달한 뒤 응답을 기다린다. 사용자가 그 요청에 명시적으로 답한 경우에만 그 답을 `resume --approve --answer`에 전달한다. 이전의 포괄적인 작업 지시, 상위 세션의 직접 수정, 테스트 통과를 사람 승인으로 대신하거나 별도 실행으로 같은 작업을 계속하지 않는다.

버그 또는 CI 실패의 원인 조사만 맡기면 investigation, 수정과 검증까지 맡기면 bug-fix로 연결한다. 기존 동작을 유지하는 코드 리팩터링은 보존해야 할 계약과 회귀 사례를 지정해 implementation으로, 공개 계약 설계도 바뀌면 technical-change로 연결한다. 승인된 원본과 관련 문서만 동기화하는 요청은 documentation-update로 전달한다.

CLI 결과에 approval_request와 request_id가 있으면 세션에서 사용자가 볼 수 있는 질문 입력 UI로 질문·선택지를 전달한다. 호스트가 질문을 표시하고도 작업을 계속할 수 있으면 그 직후 `workflow question-shown <실행 ID> --request-id <질문 ID>`로 기록하고 응답을 기다린다. 호스트가 답변까지 동기적으로 멈추면 질문 전달 여부를 미리 기록하지 않는다. 실제 답변을 받으면 같은 ID에 `resume --request-id <질문 ID> --approve --answer "<사용자의 결정>"`을 전달한다. 에이전트의 쉘에서 사람용 가상 터미널을 열어 스스로 응답하지 않는다.

화면 시안만 요청하면 ui-review 흐름을 쓴다. ui-approval 질문에는 ui_preview.path의 HTML을 먼저 보여준다. 수정 의견은 같은 request_id로 resume --revise를 사용하고, 해당 판을 명시적으로 승인한 응답만 --approve로 전달한다.

하네스 정기점검은 health-check, 담당 GitHub 이슈를 불러와 구현 범위를 분류하는 요청은 issue-triage로 연결한다. CLI가 health_notice를 반환하면 해당 지침 경로·이유·대체안과 선택지를 개발자에게 전달한다. 별도 변경 승인이 없는 동안 본 작업은 계속한다. “그대로”는 원본 유지이며 점검 스킬의 keep에 해당한다.

위임 시 분석 워커가 선별한 파일·조건·검증 방법과 현재 역할의 입력을 전달한다. prior에 read_fields가 있으면 판단에 필요한 필드를 workflow evidence로 읽는다. 필수 지침과 앞선 승인·수정 사유가 불명확하면 그 원본을 확인한다.

이번 사용자 요청에 “프론트엔드만”, “앱만”, “풀스택 전체 담당”처럼 명시된 범위가 있으면 start 또는 해당 범위 질문의 resume에 --role frontend, --role app, --role all 등으로 전달한다. 명시가 없으면 라벨과 실제 담당을 구현 전 점검에서 대조한다. 독립 계약과 분리 가능한 파일이 확인된 역할만 병렬 배정한다. 회귀 비교만 요청하면 regression-test, 기존 동작의 전후 대조까지 요청한 구현이면 --regression으로 실행한다.

시안 승인 요청에는 독립 검증이 끝난 ui_preview.path의 클릭 가능한 로컬 HTML 링크를 질문 앞에 표시한다. 호스트가 파일 링크를 지원하면 해당 링크를 쓰고, 일반 터미널에는 preview_url과 경로를 표시한다. 사용자가 시안을 열 수 없는 원격 세션이면 열람 가능한 환경을 먼저 확인한다.

담당 이슈를 맡기면 원본 저장소와 번호로 `workflow issue-context <이슈 URL>`을 먼저 조회한다. 다른 터미널이나 별도 워크트리에서는 같은 초기화 워크스페이스에 `workflow --workspace <원래 위치>`로 연결한다. “기존에 작업하던 이슈가 있습니다”와 단계·작업 위치·마지막 결과를 알려준다. 단일 중단 로컬 실행이면 `workflow continue-issue <URL>`로 같은 ID를 재개한다. 실행 중에는 진행을 관찰하고, 승인 대기는 원래 질문과 request_id를 사용한다. 환경 차단·실패는 사유를 확인한 다음 기존 resume 절차를 따른다. Orca 기록이면 반환된 orca_run의 실제 상태를 조회해 원래 Run에 연결한다. 실행이 여러 개면 역할·작업 위치를 보여주고 선택한 ID를 --run-id로 전달한다. 신규 범위를 별도 실행으로 분리하라는 명시적 지시에만 --separate-run을 쓴다.

이미 진행 중이거나 끝난 실행에 사용자가 구체적인 수정 피드백을 주면 해당 실행과 적용 역할을 식별해 `workflow feedback <ID> --role <역할> --note "<피드백>"`으로 남긴다. UI 승인 단계의 --revise는 자동 기록되므로 다시 등록할 필요가 없다. 제품 정책 결정은 기존 승인 절차를 따른다. 회고 요청에는 `workflow retrospective <ID>`의 HTML을 열어 관찰·원인·근거·예방 검사를 대조한다. 아직 원인이 열린 항목은 해당 워커 결과나 QA 근거에서 확인한 뒤 feedback --feedback-id <관찰 ID>에 --cause, --evidence, --prevention을 함께 전달한다. 프로젝트 차원의 채택·제외는 knowledge accept/dismiss로 기록한다.

로컬 실행 또는 Orca 기록에 연결한 작업의 임시 로그·스크린샷·검증 스크립트를 보관할 때는 해당 Run의 `task_folder/artifacts/`를 사용한다. 하네스가 시안·증거의 전용 경로를 제공하면 그 경로를 유지하고, 산출물의 위치를 작업일지에 남긴다.

워크스페이스의 기존 runtime 폴더 정리 요청은 `workflow organize-runtime`으로 현재 배치를 조회한다. 과거 자료를 실제로 옮길 때는 --offline 미리보기로 참조와 사용 중인 실행을 확인하고, 반환된 이동·보류 항목을 알린다.
