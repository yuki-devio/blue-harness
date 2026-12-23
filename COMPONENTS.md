# Blue Harness 구성요소 안내

정책 변경을 예로 들면, **워크플로우**가 영향 분석과 원본 편집의 순서를 정하고, **에이전트**가 각 단계의 판단을 맡으며, **스킬**이 그 일을 수행하는 절차를 제공한다. **훅**은 세션이 시작될 때 공통 규칙을 읽고, **스크립트**는 프로젝트 탐색·실행·기록을 처리한다.

작업 하나를 처음부터 따라가려면 브라우저에서 [상황별 작업 흐름도](WORKFLOWS.html)를 연다.

## 에이전트 · 누구에게 언제 맡기는가

한 역할만 쓰려면 “Blue Harness 리뷰 에이전트(reviewer)로 이 변경분을 리뷰해 줘”처럼 요청한다. 같은 CLI에서는 현재 세션이 그 역할을 수행할 수 있다. 별도 세션의 검토가 필요하면 “독립된 리뷰 에이전트에 맡겨 줘”라고 요청한다.

| 에이전트 | 하는 일 | 직접 요청하는 예 | 워크플로우에서 실행되는 때 |
| --- | --- | --- | --- |
| [harness-auditor · 하네스 정기점검 에이전트](plugins/blue-harness/agents/harness-auditor.md) | 반복 분석 지침과 깨진 참조, 단계별 입력 크기를 점검한다. | “하네스 정기점검해 줘.” | 요청 시 health-check의 audit 단계 |
| [ui-ux-reviewer · UI/UX 검증 에이전트](plugins/blue-harness/agents/ui-ux-reviewer.md) | 프로젝트 스타일 가이드와 실제 서비스 사례에 비추어 모든 상태를 검사하고 수정 지점을 설계자에게 전달한다. | “시안의 버튼 위치와 오류 동작을 검증해줘.” | 새 시안이 생성될 때마다 사용자 승인 전 |
| [ui-ux · UI/UX 설계 에이전트](plugins/blue-harness/agents/ui-ux.md) | 실제 소스와 상태별 시안을 HTML에서 비교하고 승인·수정 의견을 받는다. | “사진 등록 화면의 변경 시안을 보여줘.” | ui-review 또는 구현·버그 수정에서 동작·흐름·새 화면 시안이 필요할 때 |
| [router · 업무 분류 에이전트](plugins/blue-harness/agents/router.md) | 시작할 흐름을 고른다. | “이 요청이 버그 수정인지 정책 변경인지 분류해 줘.” | 흐름을 자동 선택하는 `workflow start auto`의 첫 단계 |
| [specification · 기획·명세 에이전트](plugins/blue-harness/agents/specification.md) | 사용자 동작·예외·인수 조건을 정의한다. | “환불 기한을 바꾸면 어떤 요구사항과 인수 조건이 달라져?” | 신규 기능의 영향 분석·요구사항 작성, 정책 변경의 영향 분석·인수 조건 갱신, 사용자 결정 전 선택지 정리 |
| [policy · 정책 원본 편집 에이전트](plugins/blue-harness/agents/policy.md) | 승인된 규칙을 소유 프로젝트의 원본에 반영한다. | “확정한 환불 기한을 REFUND-01 원본에 반영해 줘.” | 정책 변경 흐름에서 영향 분석을 마치고 원본을 편집할 때 |
| [architect · 기술 설계 에이전트](plugins/blue-harness/agents/architect.md) | API·데이터·플랫폼 계약과 호환성을 설계한다. | “기존 앱도 호환되도록 주문 API 변경안을 설계해 줘.” | 기술 변경의 영향 분석·설계 단계, 또는 기능·정책 변경의 영향 분석에서 설계 수정이 필요하다고 판정했을 때 |
| [planner · 작업 계획 에이전트](plugins/blue-harness/agents/planner.md) | 남은 작업을 팀의 Plan·Step이나 이슈 체크리스트로 나눈다. | “승인된 설계에서 남은 작업만 이슈 단위로 나눠 줘.” | 신규 기능 계획 작성, 필요한 정책 변경 계획 갱신, 기능·정책·기술 변경 리뷰 후 이슈 초안 작성, 복구 점검 후 재개 계획 작성 |
| [bug-analysis · 버그 분석 에이전트](plugins/blue-harness/agents/bug-analysis.md) | 요청·실행 기록과 실제 처리 경로를 대조해 원인과 재현 근거를 인계한다. | “CI가 실패한 원인만 조사해 줘.” | 원인 조사 또는 버그 수정의 첫 단계 |
| [preflight · 구현 전 점검 에이전트](plugins/blue-harness/agents/preflight.md) | 현재 동작과 선행 조건을 확인해 착수 가능 여부를 판정한다. | “이미 구현된 범위와 착수 전에 막힌 부분을 확인해 줘.” | 구현 착수 전, 중단된 작업의 복구 점검 단계 |
| [developer · 개발 에이전트](plugins/blue-harness/agents/developer.md) | 승인된 작업을 구현·검사하고 리뷰에 넘긴다. | “승인된 주문 취소 Step을 구현하고 검사해 줘.” | 구현 전 점검에서 남은 작업이 있을 때, 또는 리뷰·QA가 수정을 요청해 구현 단계로 돌아올 때 |
| [implementer · 단일 작업 구현 에이전트](plugins/blue-harness/agents/implementer.md) | 단일 요청의 선행 점검·수정·검증을 맡는다. | “implementer로 이 입력 오류 하나만 수정하고 테스트해 줘.” | 역할을 지정한 단일 호출에서 실행된다. 기본 구현 워크플로우의 구현 담당은 developer다. |
| [reviewer · 리뷰 에이전트](plugins/blue-harness/agents/reviewer.md) | 변경을 독립 검토해 결함·재현 조건·재작업 여부를 보고한다. | “현재 변경분을 리뷰하고 회귀 위험을 짚어 줘.” | 구현 흐름에서 QA 직전에 코드를 검토할 때, 또는 신규 기능·정책·기술 변경에서 이슈 초안을 쓰기 전에 문서를 검토할 때 |
| [pr-reviewer · PR 리뷰 에이전트](plugins/blue-harness/agents/pr-reviewer.md) | 지정한 PR의 커밋을 독립 검토해 한국어 판정·줄별 지적·검증 범위를 반환한다. | “PR #57을 리뷰해 줘.” | 특정 PR 리뷰를 명시적으로 요청했을 때 |
| [qa · 품질 검증 에이전트](plugins/blue-harness/agents/qa.md) | 실제 이용 경로를 검사해 통과 증거나 실패 재현 절차를 남긴다. | “Flutter 앱에서 마지막 허용일과 그다음 날의 환불 동작을 검증해 줘.” | 구현 흐름에서 리뷰를 통과한 뒤 인수 조건을 검증할 때 |

`bug-fix`는 결함 재현 후 `implementation`을 이어서 실행하므로 코드 리뷰와 QA도 거친다. `decision-resolution`은 사용자 승인 후 `policy-change`를 이어서 실행하므로 정책 원본 편집과 문서 리뷰도 거친다.

## 리뷰 판정과 역할별 인계 형식

리뷰는 **결론·최고 심각도 → 관점별 판정 → 지적별 근거·조치 → 미검증 범위** 순서로 읽는다. 기본 점수는 개별 결함의 영향으로 정한다. **4 Critical**은 데이터 유실·권한 경계 위반·핵심 서비스 중단, **3 High**는 주요 사용 경로 실패나 호환성 회귀, **2 Medium**은 특정 조건의 오동작이나 근거가 있는 중복 비용, **1 Low**는 제한된 개선점이다. **0**은 확인한 범위에서 지적이 없다는 뜻이다. 필수 검사를 실행하지 못한 경우에는 그 조건과 재개 방법을 남긴다.

가령 “알림 설정 저장”에서 기존 설정과 같은 값을 새 테이블에도 쓰도록 했다고 가정하자. 아래는 **가상의 리뷰 한 건**이다.

| ID·점수 | 위치와 규칙 | 재현 조건과 영향 | 판정 근거 | 조치와 재검증 |
| --- | --- | --- | --- | --- |
| F1 · 3 High | 앱 설정 읽기와 서버의 설정 갱신 경로 | 사용자가 알림을 껐지만 앱을 다시 열면 켜짐 | 기존 설정만 갱신됐고 앱은 새 테이블의 이전 값을 읽음 | 소유 원본을 하나로 정하고, 끄기 → 재실행 후 값과 발송 여부를 검사 |

새 테이블의 이름이 비슷해도 주문 시점 스냅샷처럼 수명과 보존 조건이 다르면 그 차이를 비교해 신규 설계를 인정할 수 있다. 요청 밖의 리팩터링이나 기존 API와 역할이 겹치는 헬퍼도 어느 인수 조건에 필요한지 확인한다. 코드가 없는 정책 리뷰에서는 같은 역할을 하는 원본 조항과 인수 조건을 대조한다.

| 역할 | 기본 결과에서 확인할 것 |
| --- | --- |
| router | 의도, 선택한 흐름·소유자, 분류 근거, 다음 단계 |
| specification | 조건별 현재·요청 동작, 인수 사례, 미정 결정 |
| policy | 원본 항목, 변경 전후 규칙, 적용 시점·예외·소비자 |
| architect | 기존 계약·스키마 후보, 재사용·변경·신규 사유, 호환성 검사 |
| planner | 미충족 조건, 기존 작업과의 중복, 의존성, 완료 증거 |
| preflight | 기대·관찰 결과, 착수·생략·차단의 근거 |
| developer | 변경과 인수 조건의 연결, 재사용 판단, 검사 및 리뷰 지적별 조치 |
| implementer | 기존 동작, 필요한 최소 수정, 재현 입력과 검증 결과 |
| reviewer | 의도·설계·작업 범위·검증 판정, 심각도순 지적과 위치, 재현 근거 |
| qa | 입력·환경·기대값·관찰값·증거, 실패 재현과 미검증 경로 |

PR 전용 리뷰는 코드 작성자가 영향을 이해할 수 있게 사유와 중요도를 밝히고, 실제 변경에서 근거를 재확인하며, 명시적 리뷰 명령으로 구조화된 결과를 게시한다. [Google 리뷰 댓글 가이드](https://google.github.io/eng-practices/review/reviewer/comments.html) · [Anthropic 코드 리뷰 스킬](https://github.com/anthropics/claude-plugins-official/blob/main/plugins/code-review/commands/code-review.md) · [PR-Agent](https://github.com/The-PR-Agent/pr-agent)

참고한 `jha0313/skills_repo`의 `pr-review-lite`는 저장소별 규칙 ID와 실제 확인 방법을 연결하고, 변경 자체의 위험을 코드로 계산한 뒤 의도·아키텍처·테스트를 따로 평가한다. Blue Harness에는 프로젝트의 기존 `REVIEW.md`를 읽어 근거를 인용하는 방식과 관점별 평가표를 적용했다. 위 0~4는 Blue Harness의 결함 심각도 기준이다. [원본 리뷰 절차](https://github.com/jha0313/skills_repo/blob/7047d5e693b910b53489a55fb1dd361d21098c01/pr-review-lite/SKILL.md) · [원본 점수 계산](https://github.com/jha0313/skills_repo/blob/7047d5e693b910b53489a55fb1dd361d21098c01/pr-review-lite/kit/review.py)

`codex-review`에서 가져온 판단 방식은 다른 모델이 제기한 지적도 직접 확인하고 반영·반증·미확인 이유를 남기는 것이다. Blue Harness는 지적 ID와 근거를 다음 구현·재검토 단계로 전달한다. `workflow-orchestrator`의 검증 방식을 참고해 QA에는 자동 검사 결과와 실제 이용 경로에서 관찰한 결과를 구분하도록 했다. [원본 교차 리뷰 절차](https://github.com/jha0313/skills_repo/blob/7047d5e693b910b53489a55fb1dd361d21098c01/codex-review/SKILL.md) · [원본 작업 검증 절차](https://github.com/jha0313/skills_repo/blob/7047d5e693b910b53489a55fb1dd361d21098c01/workflow-orchestrator/SKILL.md)

## 스킬 · 어떤 절차를 사용하는가

| 호출·설정 스킬 | 사용하는 때 |
| --- | --- |
| [health-check · 하네스 사용 점검](plugins/blue-harness/skills/health-check/SKILL.md) | 미결·유지 제안의 근거와 변경 선택지를 확인한다. |
| [issue-triage · 담당 이슈 분류](plugins/blue-harness/skills/issue-triage/SKILL.md) | 내 담당 이슈와 범위를 팀·개인 규칙에 따라 분류한다. |
| [ui-ux-validation · 화면·동작 독립 검증](plugins/blue-harness/skills/ui-ux-validation/SKILL.md) | 각 상태의 관찰과 외부 사례 출처, 문제·수정 지시를 해당 판에 연결한다. |
| [ui-ux-review · 화면·상태 비교](plugins/blue-harness/skills/ui-ux-review/SKILL.md) | 소스·캡처 비교, UX 전이와 빨간 변경 영역, 승인 판 이슈 보관 및 선택적 팀 시안 반영을 수행한다. |
| [orchestrate · 세션 조정](plugins/blue-harness/skills/orchestrate/SKILL.md) | 모든 세션 요청에서 답변·새 작업·기존 실행의 재개 여부를 판단하고 필요할 때 라우터 또는 Orca 코디네이터에 연결한다. |
| [init · 워크스페이스 초기화](plugins/blue-harness/skills/init/SKILL.md) | 처음 접한 워크스페이스에서 프로젝트별 역할·문서 관례·정책 원본을 조사하거나 갱신한다. |
| [setup · 실행기 설정](plugins/blue-harness/skills/setup/SKILL.md) | 프로젝트 업무 지침·양식과 역할별 실행기를 설정하며, 요청 시 Codex 네이티브 역할이나 팀 시안의 일일 동기화를 등록한다. |
| [activity · 실행 관찰과 작업일지](plugins/blue-harness/skills/activity/SKILL.md) | 현재 워크스페이스의 기록에서 실행한 워크플로우·에이전트·스킬을 확인하거나 Markdown 일지를 조회한다. |
| [deliver · 전체 작업 진행](plugins/blue-harness/skills/deliver/SKILL.md) | 자연어 요청 하나를 계획부터 검증까지 여러 단계로 처리할 워크플로우에 연결한다. |
| [route · 단일 역할 배정](plugins/blue-harness/skills/route/SKILL.md) | 특정 역할 하나를 요청했을 때 그 역할을 어느 CLI에서 수행할지 결정한다. |
| [policy · 정책 변경 요청](plugins/blue-harness/skills/policy/SKILL.md) | “환불 정책을 바꿔줘” 같은 요청에서 등록된 주제와 원본을 찾아 정책 변경 흐름을 시작한다. |
| [orca-workflow · Orca 작업 배정](plugins/blue-harness/skills/orca-workflow/SKILL.md) | Orca로 작업을 지시했을 때 단계별 지침과 실행기를 Orca의 실제 작업·워커 배정에 연결한다. |

| 단계별 스킬 | 작업 방법 |
| --- | --- |
| [impact-analysis · 영향 분석](plugins/blue-harness/skills/impact-analysis/SKILL.md) | 변경된 규칙을 참조하는 문서·코드·진행 중인 작업을 추적해 영향 범위를 정리한다. |
| [decision-request · 사용자 결정 요청](plugins/blue-harness/skills/decision-request/SKILL.md) | 미정인 규칙을 사용자가 답할 수 있는 선택지, 선택별 영향, 작업 재개 조건으로 정리한다. |
| [policy-change · 정책 편집](plugins/blue-harness/skills/policy-change/SKILL.md) | 정책 편집 단계에서 확정한 변경을 원본 항목에 적용하고 달라진 조건을 기록한다. |
| [documentation-update · 관련 문서 갱신](plugins/blue-harness/skills/documentation-update/SKILL.md) | 원본의 변경으로 요구사항·설계·인수 조건 사이에 생긴 불일치를 팀의 문서 형식에 맞춰 고친다. |
| [plan-generation · 작업 계획 작성](plugins/blue-harness/skills/plan-generation/SKILL.md) | 현재 구현과 명세의 차이를 팀이 사용하는 계획·Step·이슈 단위로 분해한다. |
| [issue-management · 이슈 작성·등록](plugins/blue-harness/skills/issue-management/SKILL.md) | 프로젝트 양식에 맞춰 초안을 작성하고, 게시 요청을 이슈 생성 단계에 연결한다. |
| [implement-step · 작업 단위 구현](plugins/blue-harness/skills/implement-step/SKILL.md) | 승인된 작업 단위를 지정된 디렉터리에서 구현하고 변경 파일과 검사 결과를 인계한다. |
| [pr-review · GitHub PR 리뷰](plugins/blue-harness/skills/pr-review/SKILL.md) | PR 생성 시 검증 결과를 요약하고, 열린 PR 리뷰 시 독립 리뷰와 인라인 지적을 게시한다. |
| [code-review · 변경분 리뷰](plugins/blue-harness/skills/code-review/SKILL.md) | 코드·문서 변경을 원본과 대조해 수정이 필요한 지적과 단순 검증 공백을 구분한다. |
| [qa-testing · 인수 조건 검증](plugins/blue-harness/skills/qa-testing/SKILL.md) | 앱·서비스·패키지 등 프로젝트 유형에 맞는 검사를 실행하고 관찰 결과와 미검증 범위를 기록한다. |

## 워크플로우 · 어떤 순서로 진행하는가

| 워크플로우 | 실행 흐름 |
| --- | --- |
| [health-check · 하네스 정기점검](plugins/blue-harness/workflows/health-check.json) | 점검 에이전트가 로컬 기록과 지침을 대조한다. |
| [issue-triage · 담당 이슈 분류](plugins/blue-harness/workflows/issue-triage.json) | planner가 이슈별 범위와 분류 근거를 반환한다. |
| [issue-create · GitHub 이슈 등록](plugins/blue-harness/workflows/issue-create.json) | “이슈 만들어 줘”라고 하면 planner가 초안을 작성하고 issue-publish가 실제 번호와 URL을 반환한다. |
| [feature-request · 신규 기능 기획](plugins/blue-harness/workflows/feature-request.json) | 새 기능의 영향·요구사항을 확인하고 필요한 설계와 계획을 작성한 뒤 문서 리뷰와 이슈 초안으로 이어간다. |
| [policy-change · 정책 변경](plugins/blue-harness/workflows/policy-change.json) | 영향 분석 → 정책 원본 수정 → 필요한 설계·계획 및 인수 조건 반영 → 리뷰 → 후속 이슈 초안 순으로 진행한다. |
| [technical-change · 기술 설계 변경](plugins/blue-harness/workflows/technical-change.json) | 기술 변경의 호환성과 영향을 조사한 뒤 설계 반영, 리뷰, 후속 작업 정리를 진행한다. |
| [implementation · 구현](plugins/blue-harness/workflows/implementation.json) | 구현 전 점검 → 필요한 API·로직 설계와 로컬 구현 계획 → 구현·검사 → 독립 리뷰 → QA 순으로 진행하고 재작업 요청을 구현 단계에 돌려보낸다. |
| [investigation · 원인 조사](plugins/blue-harness/workflows/investigation.json) | 버그 분석 에이전트가 읽기 전용으로 원인과 검증 방법을 보고하면 종료한다. |
| [bug-fix · 버그 수정](plugins/blue-harness/workflows/bug-fix.json) | 결함의 재현 조건과 기대 동작을 확인한 뒤 구현 워크플로우를 실행한다. |
| [decision-resolution · 사용자 결정 반영](plugins/blue-harness/workflows/decision-resolution.json) | 선택지를 정리해 사용자 결정을 기다리고, 승인된 답을 같은 실행의 정책 변경 단계에 넘긴다. |
| [recovery · 중단 작업 복구](plugins/blue-harness/workflows/recovery.json) | 중단된 실행의 기록과 작업 트리를 대조해 어느 단계부터 재개할지 정리한다. |

## 훅·스크립트·지침

| 구성요소 | 역할 |
| --- | --- |
| [SessionStart 훅](plugins/blue-harness/hooks/hooks.json) | 새 세션이 시작될 때 플러그인의 공통 개발 규칙을 세션에 전달한다. |
| [blue.py](plugins/blue-harness/scripts/blue.py) | CLI 진입점으로 초기화·실행기 선택·단일 역할 실행·Codex 역할 등록·워크플로우 명령을 받는다. |
| [profiles.py](plugins/blue-harness/scripts/profiles.py) | 사용자 홈, 개인 영역, 회사 프로필, 서비스·복수 저장소·Spec 등록과 고정 실행 범위를 관리한다. |
| [graph_knowledge.py](plugins/blue-harness/scripts/graph_knowledge.py) | 선택적 RDF 엔진, 근거 추출, 후보·승인·통합 판, SPARQL·SHACL 및 고정 검색 결과를 관리한다. |
| [ontology/](plugins/blue-harness/ontology/README.md) | 공통 OWL 어휘, SHACL 규칙, 의존성 및 실행 예제를 제공한다. |
| [workspace.py](plugins/blue-harness/scripts/workspace.py) | 폴더를 분석해 프로젝트 목록을 만들고 정책 키를 소유 프로젝트·원본 파일·항목 위치로 변환한다. |
| [rules.py](plugins/blue-harness/scripts/rules.py) | 프로젝트 지침과 양식을 저장·조회하고 단계에 맞게 조합해 완료 보고서의 필수 항목을 검사한다. |
| [issues.py](plugins/blue-harness/scripts/issues.py) | 프로젝트 양식 적용, GitHub 게시, 재시도 시 기존 번호·URL 복구를 담당한다. |
| [워커 관찰 훅](plugins/blue-harness/scripts/worker_hook.py) | 호스트가 제공한 서브에이전트 시작·종료와 도구 호출을 실행 로그에 연결한다. |
| [workers.py](plugins/blue-harness/scripts/workers.py) | 워커 종류와 담당 작업, 실제 Git 워크트리·브랜치를 터미널에 표시한다. |
| [pull_requests.py](plugins/blue-harness/scripts/pull_requests.py) | 리뷰 범위와 PR 커밋을 대조하고 지정한 PR에 요약 댓글 또는 줄별 리뷰를 게시한다. |
| [dashboard.py](plugins/blue-harness/scripts/dashboard.py) | 워크스페이스 실행 목록, 에이전트 배정·정책 인계 상세, 이슈와 Markdown 작업일지를 로컬 브라우저에 표시한다. |
| [harness_history.py](plugins/blue-harness/scripts/harness_history.py) | 로컬 하네스 DB에서 현재 워크스페이스에 등록된 프로젝트의 작업, 에이전트, MCP 기록을 읽는다. |
| [activity.py](plugins/blue-harness/scripts/activity.py) | SQLite 이벤트를 터미널로 중계하고 실행별 Markdown 작업일지를 출력한다. |
| [workflow.py](plugins/blue-harness/scripts/workflow.py) | 로컬 단계를 실행·기록·재개하고, Orca가 사용할 단계 지침과 진행 알림을 제공한다. |
| [플러그인 AGENTS.md](plugins/blue-harness/AGENTS.md) | 설치된 하네스가 여러 프로젝트에서 따를 소유권·문서 편집·승인·검증 규칙을 정의한다. |
| [저장소 AGENTS.md](AGENTS.md) | Blue Harness 자체를 수정할 때 사용할 원본 위치와 검증 명령을 지정한다. |
| [저장소 CLAUDE.md](CLAUDE.md) | Claude Code가 이 저장소를 열 때 저장소 지침과 플러그인 공통 지침을 함께 읽게 한다. |

## 설치 파일과 검증

| 구성요소 | 역할 |
| --- | --- |
| [Codex 마켓플레이스](.agents/plugins/marketplace.json) | Codex에 패키지 이름과 설치할 플러그인 폴더를 알려준다. |
| [Claude Code 마켓플레이스](.claude-plugin/marketplace.json) | Claude Code에 같은 플러그인 폴더를 설치 대상으로 등록한다. |
| [Codex 플러그인 매니페스트](plugins/blue-harness/.codex-plugin/plugin.json) | Codex에 표시할 이름·버전·설명과 스킬 디렉터리를 선언한다. |
| [Claude Code 플러그인 매니페스트](plugins/blue-harness/.claude-plugin/plugin.json) | Claude Code가 설치할 패키지의 이름·버전·작성자를 선언한다. |
| [하네스 테스트](tests/test_harness.py) | 프로젝트 탐색, 정책 원본 선택, 실행기 전달, 역할 등록 및 훅 동작을 검사한다. |
| [워크플로우 테스트](tests/test_workflows.py) | 단계 분기, 승인·재개, 재작업, QA 증거, Orca용 작업 지침과 알림을 검사한다. |

## 사용하는 프로젝트에 생기는 파일

| 경로 | 역할 |
| --- | --- |
| `.blue-harness/rules.json` | 프로젝트 공통·워크플로우·역할·스킬·단계별 작업 지침과 템플릿, 필수 결과 항목을 저장한다. |
| `.blue-harness/issues.json` | 이슈를 받을 프로젝트의 GitHub 저장소, 제목·본문 템플릿, 라벨 양식, 초안 작성 지침을 저장한다. |
| `.blue-harness.json` | 이 프로젝트의 기본 실행기와 에이전트별 실행기 선택을 저장한다. |
| `.blue-harness/workspace.json` | `init`이 찾은 프로젝트의 경로·설명·역할·기술과 추가로 조사할 후보를 담는다. |
| `.blue-harness/ownership.json` | 확인한 정책 원본·소유 프로젝트·관련 문서와 팀 고유의 문서 관례를 보관한다. |
| `.blue-harness/runtime/journals/*.md` | 실행마다 갱신되는 개발자용 인계·정책 결정·GitHub 변경·검증 기록이다. |
| `.blue-harness/runtime/workflows.sqlite3` | 로컬 워크플로우의 실행 상태·단계별 결과·사용자 결정·이벤트와 알림 설정을 저장한다. |
| `.blue-harness/runtime/worktrees/<실행ID>/` | `--worktree`로 실행한 작업의 독립 Git 작업 트리가 놓인다. |
| `.codex/agents/blue_*.toml` | `register-codex`로 프로젝트에 직접 등록한 Codex 네이티브 에이전트 정의를 담는다. |

## 업무별 CLI 진입점

| 업무 | Blue Harness에서 실행되는 구성 |
| --- | --- |
| 오케스트레이터, 라우터, 기획, 설계, 계획, 사전 점검, 개발, 리뷰, QA | 호스트 세션의 orchestrate, 역할별 router·specification·architect·planner·preflight·developer·reviewer·qa. Orca 세션은 orca-workflow로 배정한다. |
| 서비스·CI 실패, 업무 데이터 불일치 조사 | [원인 분석 스킬](plugins/blue-harness/skills/root-cause-analysis/SKILL.md). investigation은 보고 후 종료하고 bug-fix는 구현과 회귀 확인까지 이어 간다. |
| 프로젝트·관례 탐색, 요구사항·문맥 수집, 작업 분해 | init의 프로젝트 목록·문서 탐색, impact-analysis, plan-generation과 프로젝트별 규칙 |
| 이슈 분류·중복 확인, PR 설명과 독립 리뷰 | router, issue-management의 열린 이슈 대조, pr-review의 본문 초안·리뷰 경로 |
| 브라우저·회귀 검증, 리팩터링, 문서 동기화 | qa-testing과 프로젝트 검사 명령, implementation의 변경분 리뷰, technical-change와 documentation-update |
| 세션 인계와 지식 정리 | activity에서 해당 Run의 결정·재현 조건·근거·다음 단계를 추출한다. 데이터는 해당 프로젝트 작업일지를 기준으로 한다. |
| 서버 진단·외부 연동 예시 | 프로젝트에서 이미 제공한 진단 수단을 이용한다. 전용 클라우드 로그 수집기, 서버 설치 에이전트, Discord 게이트웨이는 제공하지 않는다. |

워크스페이스 구성 요약은 inventory.py가 init에서 생성한다. knowledge.py는 실행 근거가 있는 안티패턴 후보와 채택 이력을 프로젝트별로 관리한다.

| 구성요소 | 역할과 실행 시점 |
|---|---|
| `backend` 백엔드 에이전트 | 해당 실행에서 서버 계약·데이터·로직 변경을 맡았을 때 구현한다. |
| `frontend` 웹 프론트엔드 에이전트 | 담당 웹 변경을 구현하고 승인한 화면 상태와 API 소비 경로를 검증한다. |
| `app` 앱 에이전트 | 모바일·네이티브 앱 변경을 구현하고 대상 플랫폼의 동작을 확인한다. |
| `regression-test` 회귀 비교 워크플로우 | 지정한 과거 버전과 현재 버전에서 동일한 검사를 수행해 결과를 대조한다. |
| `reports.py` · `regression.py` | 실제 실행 결과를 대조하고 개발자용 HTML과 실행 이력을 연결한다. |
| `work_scope.py` · `parallel_work.py` | 이슈별 담당 범위를 확인하고 독립적인 역할을 별도 사본에 배정해 합류한다. |

팀 시안 관리에서 `ui-source`는 작업 폴더가 팀 코드의 화면 변경을 포함하는지 확인한다. `design-audit`는 Git 변경의 시안 반영 여부를 점검한다. `design-inbox`는 보류·검토 대기 상태를 조회하고 `design-review`는 실제 원본과 제안 사본의 차이를 보여주고 결정을 기록한다.

## 등록 프로젝트의 에이전트 인계

`run`과 로컬 workflow의 담당 에이전트는 실제 요청으로 조회한 `graph_context`를 받는다. `workflow brief --task <요청> --run-id <실제 Orca Run ID>`는 같은 Run에서 결과를 고정하고 `profile_scope`를 반환한다. `announce`에는 같은 Run ID와 실제 요청을 사용한다. 분석 역할은 discovery의 등록 원본 목록과 구조 추출 후보를 확인하고, 직접 읽은 원문 근거로 graph_candidate를 결과에 포함할 수 있다. 로컬 조정자 및 Orca announce의 결과 파일 처리에서 근거를 확인해 프로젝트 후보로 저장하고 graph_analysis 판정을 인계한다. 리뷰와 QA는 결과의 revisions, result_id, evidence 및 validation을 확인하고 `graph result`로 원문 결과를 조회한다. `unavailable` 또는 `incomplete`이면 원본을 직접 확인하고 부족한 근거를 결과에 적는다.

PR 검증은 로컬에 존재하는 base/head Git 객체 및 후보 그래프를 사용한다. PR 공개 본문은 기존 리뷰 형식을 유지하며 그래프 조회 경로는 로컬에 기록된다. 통합된 커밋 관찰과 Spec 승인 절차는 [예시](plugins/blue-harness/ontology/EXAMPLE.md)를 참조한다.
