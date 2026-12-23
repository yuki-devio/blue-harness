---
name: ui-ux-review
description: 실제 실행 화면 또는 프로젝트 자체 HTML·CSS 렌더링과 변경 시안을 상태별로 대조하고 사용자 피드백과 판별 승인을 받는다.
---

기본 산출물은 실제 소스와 사용자 상태·전이를 담은 로컬 HTML 스토리보드다. 구현 전 점검에서 기존 스타일 가이드·UX 패턴의 근거로 결과가 명확한 기존 화면 표현 변경을 `visual` 및 승인된 규칙으로 분류하면 시안을 생략하고 구현 전후 실제 화면을 검증한다. 새로운 동작, 상태, 정책, 화면 또는 미정 디자인 결정은 이 스토리보드 절차를 사용한다.

단독 시안은 `workflow start ui-review --project <프로젝트> --task "<요청>"`으로 시작한다. 구현이나 버그 수정은 같은 실행의 ui-preview 및 ui-approval을 사용한다.

1. 요청 범위의 실제 화면 소스를 읽는다. 라우트, 상태 소유자, 폼 검증, 비동기 응답, 권한, 화면 이동과 기존 디자인 토큰·폰트·컴포넌트를 기록한다. 실제 뷰포트, 배율, 테마, 언어, 로그인·데이터 조건을 고정한다. 개인 정보가 있는 실데이터 대신 같은 레이아웃을 재현하는 테스트 계정을 사용한다.
2. 기존 화면은 다음 순서로 확보한다. (a) 실제 체크아웃을 구동하고 브라우저·시뮬레이터·실기기의 해당 상태로 이동해 캡처한다. (b) 캡처가 어려우면 원본 HTML과 CSS·이미지·폰트를 아래 도구로 묶는다. React/Vue 등은 해당 라우트의 실제 컴포넌트·레이아웃·스타일·상태로 프로젝트 렌더러가 만든 정적 HTML을 사용한다. 웹 구현이 없는 네이티브 화면은 실제 위젯 테스트·프리뷰 렌더러로 출력할 수 있다. 기존 화면을 새 HTML, 디자인 도구 또는 생성 이미지로 다시 그리지 않는다. 필수 자산·상태를 확인할 수 없으면 미확인 내용과 재현에 필요한 조건을 보고한다.
3. `working_directory`는 이 판 전용 임시 작업공간이다. `source_directory`를 읽고 현재 파일·로컬 변경을 보존한 시안용 복사본을 이곳에 준비한다. 원본과 같은 구성에서 변경 대상만 편집한다. 자원 폴더나 작업공간을 재귀 복사하지 않는다. 신규 화면은 좌측에 기존 화면 없음을 표시하고, 참조한 인접 화면과 디자인 가이드를 근거로 남긴다. 기존 화면에서 처음 생기는 상태는 가장 가까운 실제 기존 상태와 비교하고 차이를 설명한다.
4. 화면마다 관련 상태를 빠짐없이 열거한다. 입력 전·포커스·유효성 오류의 위치와 문구·수정 후·제출 중·성공·실패를 실제 동작에 맞게 분리한다. 사진 추가라면 버튼 → 선택 시트/카메라 진입 → 권한 요청·거부 → 앨범 선택·취소 → 미리보기 → 업로드 진행·오류·재시도·완료를 점검한다. 해당 제품에서 가능한 분기만 넣는다. 정책이 미정인 분기는 시안에 제안으로 표시하고 승인 시 선택이 확정되게 한다. 각 상태는 **화면 제목, 진입 동작, 현재와 바뀔 동작, 변경 영역, 다음 화면과 동작**을 가진다.
5. 아래 형식으로 작업 폴더에 파일을 만든다. 기본 비교서는 로컬 HTML이며 각 상태가 좌우 한 쌍이다. 빨간 테두리는 오른쪽 시안에서 추가·변경된 컴포넌트나 섹션만 감싼다. 기존 화면의 원본 모습은 그대로 보여준다. 수정 지시를 받으면 이전 판과 피드백을 대조해 모든 영향을 받는 상태와 전이를 새 판으로 갱신한다.

### Figma 작업 파일과 담당 프레임

`design_tool=figma`를 명시하거나 기존에 등록된 서비스 Figma 파일을 선택한 경우에만 아래 Figma 절차를 적용한다. 개발자가 서비스의 작업용 Design 파일 URL을 주면 그 프로젝트의 `.blue-harness.json`의 `ui_review.figma_file`에 등록한다. 기존 설정을 보존한다. 파일 URL이 없으면 연결 위치를 안내하고 기존 소스 기반 HTML 비교서를 제공한다. 설정된 파일의 권한이나 MCP가 없으면 실패 사유를 보고하고 다른 파일을 생성하지 않는다.

1. ui-preview 총괄은 figma_target, figma_template와 실제 화면 상태를 확인한다. Orca에서는 brief의 ui_review_policy.figma_file, 담당 이슈의 소문자 owner/repo#번호(이슈가 없으면 run:orca:<Run ID>), run=orca:<Run ID>, page=이슈 시안으로 같은 target을 조립한다. 승인된 서비스 작업 파일에서 원격 Figma MCP use_figma로 `templates/figma-section.js`의 prepareIssueFrames(target, 판 폴더명, states, 짧은 작업명)를 호출한다. 함수의 반환값을 screens.json의 figma에 그대로 저장한다. 같은 섹션과 판을 재시도할 때 기존 프레임을 재사용한다. 독립된 수정판은 새 판 폴더명을 사용한다. 새 파일·프로젝트, 이슈별 페이지 또는 팀 공용 라이브러리를 생성하지 않는다.
2. 담당자는 실제 소스에서 before와 캡처 영수증을 준비한다. 원본 UI를 임의로 그리지 않는다. 각 화면 상태에 제목, viewport, pixel_ratio, 전이와 수정 범위를 기록한다. 결과 JSON의 figma_flows에 `[{"id":"photos","task":"사진 선택·재시도","states":["photo-error"]}]`와 같이 서로 겹치지 않는 담당을 반환한다. 독립 흐름 하나도 지원한다. 통합이 필요하면 screens.json.figma_integration에 task와 별도 states를 지정한다. 모든 상태에 한 명의 편집자가 있어야 한다.
3. 조정자가 작업 섹션을 열면 워커는 배정된 프레임에서 실제 컴포넌트와 변수로 설계하고 Figma download_assets로 PNG를 회수한다. 각 판의 비교 HTML에서 실물 캡처·수정 영역을 확인하고 원격 프레임 링크로 돌아간다. 독립 검증 및 사람 승인 후에도 비교 HTML과 PNG는 로컬 판의 증거로 유지한다. 과거 판을 덮어쓰거나 승인만으로 팀의 공식 원본을 바꾸지 않는다.

### Pen을 명시적으로 선택한 기존 프로젝트

`design_tool=pen`일 때 다음 Pen 절차를 적용한다.

ui-preview 담당자는 실제 사용자 동작과 상태 의존성을 기준으로 분배한다. 단일 동작, 작은 수정, 원본 PNG를 확보할 수 없는 기존 화면, Pen을 사용할 수 없는 환경에서는 기존 HTML 비교서를 직접 만든다. 여러 플랫폼에 같은 동작이 있다는 이유만으로 워커 수를 늘리지 않는다.

`pen_parallel_available=true`이고 독립 흐름이 둘 이상이면 같은 작업판의 `working_directory`에 기존 소스의 기준 PNG와 캡처 영수증, 공통 스타일·전이·플랫폼·변경 영역을 담은 `screens.json`을 준비한다. 기존 화면은 실제 스크린샷, 새 화면은 디자인 가이드 근거를 사용한다. 모든 상태의 viewport는 논리 픽셀, pixel_ratio는 실제 배율이다. after는 실행기가 실제 Pen 프레임을 내보내 채운다. 담당자는 이 단계에서 오른쪽 시안을 또 그리지 않는다.

결과 JSON에 예를 들어 `"pen_flows":[{"id":"photo","task":"사진 추가부터 오류·재시도까지 설계","states":["photo-empty","photo-retry"]},{"id":"shipping","task":"배송 방식 선택과 입력 오류를 설계","states":["shipping-edit"]}]`를 포함한다. 동일 상태에 편집자가 두 명 생기지 않게 한다. 두 흐름을 한 화면에서 조합하거나 교차 동작을 보여줘야 하면 screens.json에 `"pen_integration":{"task":"업로드 중 배송 방식 변경과 저장 버튼 상태를 함께 표시","states":["product-edit-combined"]}`를 넣는다. 통합 담당자가 독립 흐름이 끝난 뒤 해당 프레임을 편집한다. 모든 상태는 독립 흐름 또는 통합 단계 한 곳에 속해야 한다. 각 프레임 제목·설명과 regions는 실제 변경 위치를 기준으로 지정하고 독립 검증에서 실제 내보낸 결과와 대조한다.

하위 워커는 지정된 draft.pen의 프레임 ID만 MCP로 편집한다. 파일 참조가 필요한 이미지는 판 폴더 아래 pen-assets/<흐름 ID>/에 보존하고 문서 상대 경로를 사용한다. 편집 후 실제 PNG로 만든 HTML 한 건을 검증하고 사용자가 판 전체를 승인한다. 로컬 전체 시안과 팀 공유 시안은 승인 절차를 통해 갱신한다.

### 플랫폼 범위와 배치

프로젝트 라우트·매니페스트와 승인 문서에서 적용 범위를 확인한다. 기본 affected 모드는 이번 변경이 적용되는 플랫폼만 렌더링한다. platform_scope의 applies, source, reason으로 근거를 밝힌다. all 모드에서는 PC 웹·모바일 웹·앱을 모두 제시하고 미출시 플랫폼은 applies=false, kind=new인 제안 전용 화면으로 표시한다. 기준 화면은 해당 플랫폼의 실제 캡처 또는 소스 렌더링으로 확보한다.

매 화면에 판이 바뀌어도 유지되는 `screen_id`(예: editor), 화면 안의 UX 상태에 `logical_state`(예: empty, invalid), 각 플랫폼의 렌더링에 고유한 `id`, `platform`, `viewport`, PNG의 `pixel_ratio`(기본 1)를 부여한다. 플랫폼 고유 상태가 있으면 platform_exceptions[화면ID/논리상태][해당 상태가 없는 플랫폼]에 이유를 적는다. all 모드에서는 세 플랫폼의 상태와 행동이 모두 대응되어야 한다. `transitions`의 event는 플랫폼 간에 같은 사용자 의도를 식별하는 고정 키이고 action은 실제 조작 문구, to는 같은 플랫폼 안의 목적 상태 ID다. 카메라 권한, 파일 선택기, 앱 뒤로 가기처럼 기기마다 다른 흐름은 대응하는 사용자 행동·결과를 각 시안에 그리고 차이를 설명한다. 같은 결과로 가는 취소와 완료 등도 서로 다른 event로 기록한다. 적용된 동작·오류·복구 경로가 실제 소스에 있는지 확인한다.

프로젝트 시안·스타일 가이드와 인접 컴포넌트에서 결정한 배치를 우선한다. 정의가 비어 있으면 style_guide의 ‘원본 우선순위와 행동 배치’를 사용한다. 각 상태는 현재 사용자가 답해야 할 질문, 주 행동, 취소·닫기, 다른 화면으로 이동하는 링크를 구분한다. 액션이 좁은 폭에서 우연히 두 줄로 꺾이면 그룹 단위로 정렬해 다시 시안을 만든다.

### 기준 화면 확보

`capture_helper`는 설치된 scripts/ui_capture.py다. 터미널에서 명령을 실행할 때 실제 경로로 치환한다. 결과 파일은 새 판의 working_directory 안에 만든다.

```sh
# 정적 원본과 로컬 CSS·자산을 그대로 묶기
python3 "$CAPTURE" --source "$SOURCE" --html pages/editor.html --output "$DRAFT/before.html"
# 프로젝트 네이티브 화면에서 상태 재현 후 PNG로 캡처하는 예
python3 "$CAPTURE" --source "$SOURCE" --file lib/editor.dart --output "$DRAFT/before.png" -- adb exec-out screencap -p
```

웹에서는 마지막 명령 자리에 실제 브라우저의 해당 상태 스크린샷을 PNG로 표준 출력하는 프로젝트 테스트 명령을 넣는다. SSR은 실제 렌더러 명령, 근거 파일별 --file, 출력 before.html을 사용한다. 번들에 필요한 스타일·폰트·이미지는 로컬에서 해석 가능해야 한다. 캡처 명령에 다른 이미지를 복사하거나 캡처 영수증을 직접 작성하지 않는다. 오른쪽 HTML도 시안용 복사본에서 동일 절차로 묶거나 오프라인 상태 렌더링으로 내보낸다. 오른쪽 PNG는 실제 시안 렌더링 또는 팀이 선택한 디자인 도구 출력으로 준비한다.

### screens.json과 승인

```json
{
  "platform_scope": {
    "desktop-web":{"applies":true,"source":"pages/editor.html","reason":"웹 편집기"},
    "mobile-web":{"applies":false,"source":"pages/editor.html","reason":"이 예시는 PC 전용 편집기"},
    "app":{"applies":false,"source":"pages/editor.html","reason":"이 작업은 웹 편집기 범위"}
  },
  "capture_evidence": "대상 체크아웃·라우트·재현 명령·기기·데이터 조건 및 참조 디자인 가이드",
  "design_targets": [],
  "source_files": ["pages/editor.html", "styles/editor.css"],
  "states": [
    {"id":"pc-saved","screen_id":"editor","logical_state":"saved","platform":"desktop-web","kind":"existing","title":"편집 · 저장 완료","trigger":"저장 성공","description":"결과 영역에 완료 메시지를 표시한다.","viewport":[1280,900],"before":"pc-before.html","after":"pc-saved.html","regions":[[5,20,60,8]],"transitions":[]},
    {"id":"web-saved","screen_id":"editor","logical_state":"saved","platform":"mobile-web","kind":"new","title":"편집 · 저장 완료","trigger":"저장 성공","description":"좁은 화면의 완료 메시지 제안.","viewport":[390,844],"after":"web-saved.html","regions":[[5,24,90,8]],"transitions":[]},
    {"id":"app-saved","screen_id":"editor","logical_state":"saved","platform":"app","kind":"new","title":"편집 · 저장 완료","trigger":"저장 성공","description":"앱 내 결과 메시지 제안.","viewport":[393,852],"after":"app-saved.html","regions":[[5,22,90,8]],"transitions":[]}
  ]
}
```

예시는 한 종료 상태의 세 가지 표현이다. 전이가 있다면 예를 들어 PC 미입력 상태의 transitions에 `{"event":"save","action":"저장 클릭","to":"pc-error"}`를 넣고 모바일 웹과 앱에도 대응 동작과 해당 플랫폼의 오류 상태를 넣는다. 실제 파일·문구·좌표·상태를 사용한다. regions는 왼쪽 위 기준 x, y, 너비, 높이의 백분율이다. 신규 화면만 kind=new로 두고 before를 생략한다. 모든 상태 ID는 고유하며 transitions는 해당 사용자 행동의 결과 ID를 가리킨다. 내용과 경계를 브라우저에서 직접 확인한다. 로컬 엔진이 ok 결과 직후 비교서를 생성한다. Orca 등 외부 조정자는 `python3 <설치경로>/scripts/ui_review.py --source <실제 소스> --directory <판 전용 폴더>`로 같은 검증과 HTML 생성을 수행한다.

호스트는 comparison.html을 클릭 가능한 로컬 파일로 보여주고 승인/수정 의견을 묻는다. 단독 터미널은 기본 브라우저에서 연다. 로컬 승인에는 `workflow resume ID --request-id KEY --approve --answer "승인"`, 수정 요청에는 `workflow resume ID --request-id KEY --revise --answer "구체적인 지시"`를 쓴다. 사용자 응답 전에는 다음 단계로 진행하지 않는다.

### 이슈 이력과 팀 시안

작업 이슈를 받은 조정자는 원본 GitHub URL을 --issue-url로 전달한다. 실행마다 여러 판을 보관하며 대시보드의 **화면 시안** 또는 `workflow ui-reviews --issue OWNER/REPO#123`에서 다시 연다. 이슈가 없는 요청은 독립 실행으로 보관한다.

ui-preview는 screens.json의 최상위 design_targets 배열에 워크스페이스 기준 경로를 기록한다. 전달된 design_candidates에서 실제 대상 화면을 대조하고, ownership_file이 가리키는 소유권 설정의 프로젝트 역할·문서 예시와 실제 기획·정책·디자인 프로젝트를 탐색하고, 해당 화면을 관리하는 파일을 직접 확인한다. 이름이 spec인지에 의존하지 않는다. 관계없는 파일은 제외하고 관련 팀 시안이 없으면 빈 배열을 넣는다. 승인된 HTML은 하네스의 로컬 기록이며 별도 팀 원본 반영 여부를 묻는다. 경로를 보여주고 실제 답변을 받으면 현재 질문의 --request-id, --approve, --answer 반영 또는 --answer 건너뛰기로 기록한다.

ui-sync에서는 새 비교서를 만들지 않는다. approved_ui.path에서 승인 내용을 읽고 working_directory 아래에 복사된 지정 파일에만 화면과 UX 변경을 반영한다. 다화면 원본의 기존 나머지 부분, 링크와 포맷을 유지한다. pen·디자인 바이너리는 실제 형식용 도구에서 다시 열어 검증한다. 지원 도구가 없으면 차단 원인을 반환한다. 코드나 다른 문서의 변경, Git 게시, 새 시안 파일 생성은 이 단계의 대상 밖이다.

ui-flow 단계에서는 사용자 과업과 진입·주 행동·종료 경로를 handoff.constraints, 확인할 시나리오를 handoff.checks로 전달한다. 비교 HTML은 ui-preview 단계에서 만든다.

설계 전에 style_guide의 프로젝트 기준과 개발자 규칙을 읽고 적용 토큰·예외를 정한다. 독립 검증자가 돌려준 prior의 validation.findings는 상태별로 수정하고 재현 조건과 수정 위치를 요약한다. 모든 새 판은 ui-design-review를 다시 거친다.

수정판은 previous_preview.path 옆의 screens.json·캡처·캡처 영수증과 검증 지적을 확인한다. 원본 소스·기기 조건·데이터가 같은 상태의 자료만 이전 판에서 새 작업 폴더로 복사한다. 변경된 상태와 연결 경로만 다시 렌더링하고 전체 상태·전이는 매니페스트에 유지한다. 동작 변경은 해당 상태 설명·전이와 실행 근거에 기록한다. 이미 확인한 무관한 전체 빌드·DB 검사는 반복하지 않는다. 캡처의 실제 소스나 동작이 달라지면 해당 검사를 다시 실행한다.

안정적인 screen_id는 다음 이슈에서도 같은 화면에 재사용한다. 설계 전에 `workflow design-master`에서 프로젝트의 화면 ID와 최근 승인판을 확인한다. 로컬 전체 시안은 사용자 승인 시점에 자동 갱신된다. 담당자에게 비교 HTML과 전체 시안 경로를 함께 알려준다. ui-sync-choice에서는 변경 제안 작성을 결정한다. 이후 design-review에서 실제 원본 파일의 차이를 검토한다.

팀 시안별로 screens.json의 design_scope[팀 파일 경로]에 change(이번 이슈의 변경), prerequisite(먼저 있어야 하는 화면·컴포넌트), anchor(기존 요소의 Pen 노드 ID 또는 원본에서 한 번만 나타나는 구체적 마크업·문구)를 기록한다. 기존 요소의 색을 바꿀 때 확인할 대상은 그 요소다. 화면 전체의 제목을 근거로 대신하지 않는다. 이번 이슈가 요소를 새로 만드는 경우에는 이를 배치할 기존 컨테이너를 확인한다. 원본에 요소가 없으면 이전 이슈의 변경을 대신 만들지 않는다. 알고 있는 선행 이슈만 prior_issue에 기록한다. 이후 생성될 요소의 식별자를 모르면 anchor를 비워 둔다. 선행 대기는 팀 시안에만 적용된다. ui-sync는 제출한 작업 사본의 해당 범위만 편집한다.
