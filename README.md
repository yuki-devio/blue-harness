# Blue Harness

같은 플러그인을 Claude Code와 Codex에서 사용한다. 계획, 정책 변경, 구현, 리뷰에 각각 실행기를 지정할 수 있다. 한 종류의 CLI만 쓰는 프로젝트는 그 CLI만 설치하면 된다.

지식 조회, 영향 분석, 설계·개발·PR 검증 및 지식 갱신 주기는 [지식 기반 개발 흐름](KNOWLEDGE-WORKFLOW.md)에서 확인할 수 있다.

에이전트·스킬·워크플로우·훅·스크립트의 역할과 파일 위치는 [구성요소 한 줄 안내](COMPONENTS.md)에서 확인할 수 있다.

[상황별 작업 흐름도](WORKFLOWS.html)를 브라우저로 열고 작업 상황과 실행 경로(Orca 또는 일반 CLI)를 고르면 단계별 에이전트, 호출 스킬, 작업 내용과 완료 결과를 볼 수 있다. GitHub 이슈 링크 조회·새 이슈 등록, 정책 추가·변경, 기능 기획·구현, 버그 수정, 기술 설계, 결정 대기, 복구, 단독 리뷰를 다룬다.

## 다른 컴퓨터에 설치

Git, Python 3.8 이상, 사용할 CLI가 필요하다. 아래 명령은 macOS·Linux·WSL의 셸 기준이다. 역할 실행에는 선택한 CLI의 로그인이 필요하다. 아래에서 사용할 CLI의 명령을 실행하면 GitHub에서 플러그인을 설치한다.

**Claude Code**

```sh
claude plugin marketplace add https://github.com/yuki-devio/blue-harness.git
claude plugin install blue-harness@blue-tools
claude plugin list
```

**Codex**

```sh
codex plugin marketplace add https://github.com/yuki-devio/blue-harness.git
codex plugin add blue-harness@blue-tools
codex plugin list --marketplace blue-tools
```

로컬 복사본이나 ZIP으로 설치하려면 이 README와 숨김 폴더 `.agents`, `.claude-plugin`이 있는 디렉터리에서 첫 명령의 URL 자리에 `"$PWD"`를 사용한다. 두 CLI에서 모두 대화하려면 각각 설치한다. 설치 후 작업할 Git 프로젝트에서 새 세션을 연다. Claude Code는 플러그인 에이전트와 스킬을 읽는다. Codex에서 세션 시작 규칙을 자동으로 읽으려면 `/hooks`에서 Blue Harness의 세션 시작·서브에이전트·도구 관찰 훅을 검토하고 신뢰한 뒤 새 세션을 연다. 훅은 패키지에 포함된 공통 규칙을 세션에 전달한다. 프로젝트 파일에 쓰는 작업은 별도로 요청할 때만 수행한다.

미등록 프로젝트의 실행 DB와 작업일지는 작업 폴더의 `.blue-harness/runtime/`에, 프로젝트 구성과 GitHub 이슈 색인은 `.blue-harness/workspace.json`에 저장된다. 초기화하거나 로컬 DB를 열 때 하네스가 해당 경로에 대한 Git 제외 규칙을 만든다. 이미 Git이 추적하는 파일은 이 규칙으로 제외되지 않으므로 기존 저장소는 `git ls-files -- .blue-harness/runtime .blue-harness/workspace.json`으로 확인할 수 있다. 팀이 공유하는 소유권·이슈 양식·작업 규칙은 개별적으로 버전 관리할 수 있다.

## 사용자 프로필과 프로젝트 지식

플러그인 설치 후 사용자 홈 기반의 등록 및 그래프 관리를 선택할 수 있다. 기존 설치와 미등록 프로젝트는 워크스페이스의 설정과 실행 기록을 계속 사용한다. 회사별 프로필에는 서비스별 복수 Git 저장소와 기존 MD·HTML Spec 파일이나 문서 저장소·디렉터리 경로를 연결한다. 개인 개발 지식은 모든 프로필에서 사용할 수 있다.

```sh
python3 "$BLUE_RUNNER" profile init
python3 "$BLUE_RUNNER" profile create example-company
python3 "$BLUE_RUNNER" project register example-company example-shop \
  --repo api=/path/to/api --repo web=/path/to/web \
  --spec requirements=/path/to/spec-directory --spec policy=/path/to/policy.html \
  --integration-ref refs/heads/main
python3 "$BLUE_RUNNER" project detect /path/to/api
```

등록한 저장소에서 CLI를 호출하면 해당 프로필과 서비스가 탐지된다. 사용자 홈은 기본 `~/.blue-harness`이며 `BLUE_HARNESS_HOME`으로 다른 폴더를 지정할 수 있다. 기존 실행은 `python3 "$BLUE_RUNNER" --profile legacy workflow journal <실행ID>`로 기존 워크스페이스에서 조회한다.

그래프 도구는 별도로 설치하는 RDFLib, OWL-RL, pySHACL 엔진을 사용한다. 설치 경로와 실제 명령, 근거 조회, 개인·회사·프로젝트 온톨로지 승인 및 PR 검증은 [지식 그래프 사용 예시](plugins/blue-harness/ontology/EXAMPLE.md)와 [전체 저장 구조](STORAGE.md#사용자-홈과-등록-프로젝트)에서 확인할 수 있다.

등록 직후 `graph --profile example-company --project-id example-shop discover`로 원본 범위와 추출 후보를 확인한다. 개발 착수 시 분석 워커는 같은 원본 범위, 관련 관계, 누락 후보를 전달받는다. [전체 폴더 구조 및 회원탈퇴 영향 분석 예시](STRUCTURE.md)에서 한 번에 확인할 수 있다.

## 여러 프로젝트 초기화와 정책 변경

플러그인 설치 후 **함께 사용할 프로젝트들을 담은 공통 상위 폴더**에서 새 대화를 연다. 이 폴더는 Git 저장소일 필요가 없다.

1. Claude Code에서는 `/blue-harness:init`, Codex에서는 “Blue Harness init으로 이 폴더를 분석해줘”를 실행한다. 에이전트가 하위 저장소, 모노레포 패키지, 문서 전용 프로젝트의 역할을 조사한다. 파일 확장자와 무관하게 추가 검토할 디렉터리는 `candidate_directories`에 담는다. Flutter 앱, 공용 패키지, 데이터 파이프라인, 자체 제작 도구 등 각 프로젝트의 실제 책임을 `roles`, 사용 기술을 `technologies`에 자유롭게 기록한다. README와 매니페스트에서 근거를 찾고 실제 정책 ID·문서 링크·도메인 설명을 확인한다.
2. 결과는 이 폴더의 `.blue-harness/workspace.json`(프로젝트 설명·역할·근거와 정책 후보)과 `.blue-harness/ownership.json`(확인된 소유권, 프로젝트별 문서 관례 및 관련 문서)에 저장된다. 문서 이름·포맷·갱신 방법과 근거 파일을 각 프로젝트의 `documents`에 보관한다. 단일 기획서, 도메인별 정책, 이슈 기반 체크리스트 등 팀에서 쓰는 방식을 따른다. 같은 저장소의 하위 linked worktree는 작업 사본으로 별도 표시한다. 원본이 둘로 보이면 init이 미확정 주제와 후보를 보고한다.
3. 하위 프로젝트 어느 곳에서든 “Blue Harness로 환불 기한을 14일로 변경해줘”라고 요청한다. 정책 스킬이 주제를 등록된 키로 해석하고, 소유 프로젝트에서 정책 에이전트를 실행한다. 에이전트는 원본을 갱신하고, 설계·인수 조건·진행 중인 Step의 영향과 서비스별 후속 작업을 확인한다.
4. 프로젝트 추가·이동 시 같은 상위 폴더에서 init을 다시 실행한다. 단순 재스캔은 ownership.json을 보존한다. 분석 중 기존 매핑이 실제 파일과 충돌하면 해당 원본을 재확인한다.

예를 들어 기획 저장소의 환불 정책을 백엔드와 화면이 함께 참조하면 다음 형태가 된다. 각 경로와 ID는 해당 워크스페이스에서 확인한 값을 쓴다.

```json
{
  "projects": {
    "handbook": {"description": "결제 요구사항과 정책 원본 관리", "roles": ["기획", "정책 관리"],
      "documents": {"기획서": {"usage": "정책은 같은 파일의 규칙 섹션에 반영한다.", "examples": ["handbook/billing/refunds.md"]},
                    "작업 이슈": {"usage": "작업 계획과 체크리스트는 이슈 본문에 관리한다.", "examples": []}}}
  },
  "policies": {
    "REFUND-01": {
      "project": "handbook",
      "source": "handbook/billing/refunds.md",
      "related": {"acceptance": ["handbook/checkout/acceptance.md"]}
    }
  }
}
```

터미널에서는 아래의 `BLUE_RUNNER`를 지정한 뒤 대상 상위 폴더에서 실행한다.

```sh
python3 "$BLUE_RUNNER" init . --runtime claude
python3 "$BLUE_RUNNER" policy-target --topic REFUND-01
python3 "$BLUE_RUNNER" run policy --topic REFUND-01 --runtime codex --task '환불 기한을 14일로 변경'
```

`init`은 선택한 CLI로 실제 문서를 읽고 소유권을 분석한다. `init --scan-only`는 모델 호출 없이 프로젝트 목록·후보와 기존 매핑의 유효성을 검사한다. 기존 정책 키에 원본이 없거나 이동한 경우 실행기는 정책 작업을 시작하기 전에 해당 경로를 보고한다.

## 첫 작업

작업할 프로젝트에서 Claude Code 또는 Codex를 열고 다음과 같이 요청한다.

> Blue Harness setup으로 Claude Code를 주 실행기로 쓰고 리뷰만 Codex에 맡기게 설정해줘.

> Blue Harness deliver로 빈 검색어에서 발생하는 오류를 수정해줘. 빈 검색어와 정상 검색어를 모두 검증해줘.

Claude Code에서는 `/blue-harness:setup`, `/blue-harness:deliver`, `/blue-harness:route`로도 호출할 수 있다. 단일 역할만 원하면 “Blue Harness route로 현재 변경을 Codex reviewer에게 검토시켜줘”처럼 요청한다.

| 역할 | 전달받는 내용 | 반환하는 내용 |
| --- | --- | --- |
| planner | 요청, 프로젝트 지침, 현재 동작 | 범위, 인수 기준, 검증 계획 |
| implementer | 계획과 인수 기준 | 변경 파일, 실행한 검사와 결과 |
| policy | 확인된 정책 키, 원본, 관련 문서 | 원본 변경, 문서 검증, 구현 영향 |
| reviewer | 비교 기준, 변경 범위, 검증 증거 | 재현 가능한 결함, 미검증 항목 |

## Orca 세션에서 지시하기

> Orca 오케스트레이션으로 환불 정책을 14일로 바꿔줘. 프로젝트에서 쓰는 문서 형식을 따라줘.

이 요청에서 **Orca가 세션을 열고 작업을 분배한다**. Blue Harness의 `orca-workflow` 스킬이 워크스페이스의 정책 원본과 policy-change 단계 정의를 읽는다. Orca 코디네이터가 영향 분석을 specification 워커에 배정한 뒤, 결과에 따라 결정 대기, policy 워커의 원본 수정, 필요한 설계·계획 변경, 독립 리뷰를 진행한다. 워커별 Claude Code·Codex 선택은 같은 프로젝트 설정에서 가져온다. Orca의 Run·Task·Dispatch에서 실제 배정과 질문·완료를 확인한다.

별도의 모드 전환은 필요 없다. 일반 터미널 작업은 계속할 수 있다. 같은 요청의 같은 단계를 Orca와 독립 로컬 실행에 각각 배정할 때, 또는 서로 다른 작업이 같은 파일을 동시에 쓸 때는 중복 변경이 가능하다. Orca와의 연결에는 그 컴퓨터의 Orca 런타임과 orchestration 스킬이 필요하다. 버전에 맞는 CLI 가이드로 Run과 Dispatch를 만들며, 아래 두 명령은 코디네이터가 읽는 단계 정의와 작업 지침만 출력한다.

```sh
python3 "$BLUE_RUNNER" workflow show policy-change
python3 "$BLUE_RUNNER" workflow brief policy-change --step impact --topic REFUND-01 --host claude
```

Orca worktree가 분석한 공통 폴더 밖에 있으면 `workflow --workspace /path/to/suite brief ...`로 기준 폴더를 지정한다. `working_directory`는 등록된 소유 프로젝트다. 별도 worktree에 배정하면 코디네이터는 저장소 기준 상대 경로가 그 worktree의 원본 문서를 가리키는지 확인한다.

## 프로젝트별 작업 지침과 산출물 양식

10개 에이전트에는 역할별 기본 평가 기준과 인계 형식이 있다. 리뷰에 쓰는 점수표, 중복 스키마 판정 예시와 역할별 기본 보고서는 [구성요소 안내](COMPONENTS.md#리뷰-판정과-역할별-인계-형식)에서 확인할 수 있다. 리뷰 단계는 프로젝트 루트에 기존 `REVIEW.md`가 있으면 읽어서 해당 규칙·검사 근거를 적용한다. 다른 경로의 팀 지침은 해당 범위에 `"instruction_files": ["docs/리뷰지침.md"]`로 연결한다.

“앞으로 모바일 앱 QA는 재현 기기와 관찰 결과를 남겨 줘”, “백엔드의 기술 설계는 기존 설계 템플릿으로 작성해 줘”처럼 요청한다. `setup`이 해당 프로젝트의 `.blue-harness/rules.json`을 갱신한다. 규칙을 바꾼 뒤 다음 단계나 단일 역할 호출부터 새 내용을 읽는다. “이번 리뷰만” 지정한 조건은 그 요청에 전달한다. 팀원과 공유하려면 규칙 파일과 참조한 템플릿을 프로젝트 저장소에 포함한다.

예를 들어 `apps/mobile/.blue-harness/rules.json`에 다음 설정을 저장할 수 있다. `template_file`은 그 프로젝트에 실제로 있는 UTF-8 파일의 상대 경로다.

```json
{
  "common": {"instructions": ["변경 근거로 현행 요구사항의 항목을 인용한다."]},
  "workflows": {"bug-fix": {"instructions": ["최초 제보의 재현 입력을 유지한다."]}},
  "roles": {"reviewer": {"required_fields": ["검토 범위", "재현 근거"]}},
  "skills": {"plan-generation": {"template_file": "docs/templates/작업계획.md"}},
  "steps": {"bug-fix/qa": {
    "template": "검증 환경 → 검증 절차 → 관찰 결과",
    "required_fields": ["검증 환경", "관찰 결과"]
  }}
}
```

| 원하는 적용 범위 | 선택 예시 |
| --- | --- |
| 기획서·PRD의 요구사항 작성 단계 | `steps.feature-request/requirements` |
| 정책 원본 편집과 인수 조건 갱신 | `steps.policy-change/policy`, `steps.policy-change/acceptance` |
| 기술 설계, 작업 계획, 구현 절차 | `roles.architect`, `skills.plan-generation`, `skills.implement-step` |
| 여러 워크플로우의 리뷰·QA | `roles.reviewer`, `roles.qa` |
| 버그를 재현하는 단계 또는 버그 수정 후 QA만 | `steps.bug-fix/reproduce`, `steps.bug-fix/qa` |

에이전트는 **공통 → 워크플로우 → 역할 → 스킬 → 워크플로우/단계** 순으로 지침과 필수 항목을 합친다. 템플릿은 일치하는 가장 구체적인 범위의 것을 사용한다. 지침은 원본 문서나 기존 팀 형식에 작업할 때도 적용된다. `required_fields`는 성공 보고서의 `report`에 있어야 하는 비어 있지 않은 문자열 항목이다. 로컬 실행기는 누락된 항목명을 알려 주고 해당 단계에서 멈춘다. 실제 작성 내용·동작의 적합성은 리뷰와 QA에서 확인한다. 완료한 단계의 보고서와 적용 범위는 `workflow status <ID>`에 남고 다음 단계로 전달된다.

```sh
# 프로젝트 지침 파일 전체와 참조 템플릿을 확인한다.
python3 "$BLUE_RUNNER" rules validate --project apps/mobile

# 단일 역할에 전달할 규칙과, 실제 버그 QA 단계에 전달할 규칙을 각각 확인한다.
python3 "$BLUE_RUNNER" rules show --project apps/mobile --role reviewer
python3 "$BLUE_RUNNER" workflow brief bug-fix --step qa --project apps/mobile

# 한 범위의 요청한 키만 변경한다. 배열은 전달한 값으로 교체한다.
python3 "$BLUE_RUNNER" rules set --project apps/mobile --scope roles --name reviewer <<'JSON'
{"required_fields": ["검토 범위", "재현 근거", "미검증 항목"]}
JSON
```

정책 작업은 `--topic`으로 확인한 원본 소유 프로젝트, 이슈 초안은 `--issue-project`가 지정한 프로젝트, 나머지는 작업 프로젝트의 설정을 읽는다. 로컬 worktree와 Orca 모두 초기화한 원래 프로젝트의 규칙을 사용한다. Orca는 같은 `workflow brief`를 워커에 전달하고, 코디네이터가 `rules check --brief brief.json --result result.json`으로 응답을 검사한다. GitHub에 게시할 본문·제목·라벨은 아래의 `issues.json`이 담당한다.

## 담당 이슈 분류와 개인 설정

“내가 담당한 열린 이슈를 작업 범위별로 분류해 줘”라고 하면 `issue-triage`를 실행한다. 저장소나 Projects 보드를 지정할 수 있다. 한 이슈 안에서도 체크리스트 항목별로 분류하며 결과에 번호·링크·근거를 남긴다. 명시된 분류 기준이 없으면 미분류로 표시한다.

- **이번 조회만** 적용할 분류 기준은 요청에 함께 적는다.
- **팀 기준**은 해당 프로젝트의 `.blue-harness/rules.json`에 저장한다.
- **내 기준**은 “이 프로젝트에서 나에게만 이슈 본문의 1차·2차 제목에 따라 나눠 줘. 해당 제목이 없으면 미분류로 둬”처럼 요청한다. `setup`이 프로젝트별 `.blue-harness/runtime/personal-rules.json`에 기록한다. 같은 프로젝트의 규칙과 함께 로드되며, 개인 파일은 Git 제외 대상이다.

플러그인 업데이트와 `init` 재실행은 이 두 규칙 파일을 보존한다. 설치 캐시 안에 직접 편집한 역할·스킬 파일은 업데이트 때 교체될 수 있다. 개인 규칙은 작성한 컴퓨터의 해당 체크아웃에 적용된다. 예를 들어 아래 명령은 이슈 분류 스킬에만 개인 설정을 추가한다.

```sh
python3 "$BLUE_RUNNER" rules set --personal --project app --scope skills --name issue-triage <<'JSON'
{"instructions":["이슈 본문에서 1차와 2차 제목 아래의 작업을 각각 분류한다. 근거가 없으면 미분류로 둔다."]}
JSON
python3 "$BLUE_RUNNER" workflow brief issue-triage --step triage --project app
```

## 워커 인계와 하네스 정기점검

분석 워커는 다음 단계에 필요한 파일·섹션, 제약, 검증 방법을 `handoff`로 전달한다. 로컬 오케스트레이터는 배정 역할에 맞는 선행 결과를 선택하고 긴 보고서는 번호로 연결한다. 필요한 원문은 `workflow evidence <실행 ID> --entry <번호> --field report`로 조회한다. 전체 이력은 기존 `workflow status <실행 ID>`에 남는다.

`init`과 로컬 작업 시작 시 반복 전수 분석 지침을 발견하면 파일·줄·예상 중복과 대체 문구를 제안한다. 명시적으로 동의한 원본·범위만 호스트 세션이 수정한다. 대시보드 **하네스 정기점검**에서 미결·유지 항목과 최근 워커 입력 크기를 확인한다. “하네스 정기점검해 줘”는 점검 에이전트를 요청 시 실행한다. CLI에서 직접 사용할 수도 있다.

```sh
python3 "$BLUE_RUNNER" workflow start health-check --task '반복 분석 지침과 인계 누락 점검'
python3 "$BLUE_RUNNER" workflow health check
python3 "$BLUE_RUNNER" workflow health keep <제안-ID>
```

점검기는 프로젝트 내 중첩 지침, 접근 가능한 Codex·Claude 개인 지침과 Claude 프로젝트 메모리 색인에서 후보를 찾는다. 별도 위치의 Markdown 지침은 `BLUE_HARNESS_INSTRUCTION_FILES`에 절대경로를 콜론으로 구분해 지정할 수 있다. 최초 후보는 문구와 파일 참조에 대한 검사 결과다. 점검 에이전트가 실제 적용 범위와 예외를 확인한다. 측정값은 하네스가 로컬 CLI로 넘긴 프롬프트의 UTF-8 바이트 수다. 호스트가 별도로 삽입한 입력과 실제 청구 토큰은 측정 범위 밖이다.

## GitHub 이슈 생성과 프로젝트별 양식

“모바일 앱의 알림 설정 버그를 **GitHub 이슈로 만들어 줘**”라고 하면 `planner`가 초안을 작성하고 `issue-publish` 단계가 GitHub에 등록한다. 완료 결과의 `issue.number`와 `issue.url`은 GitHub가 반환한 값이다. 게시할 컴퓨터에는 GitHub CLI(`gh`)와 해당 저장소에 이슈를 만들 수 있는 로그인이 필요하다.

```sh
# 이슈 한 건 생성
python3 "$BLUE_RUNNER" workflow start issue-create --project apps/mobile --task '푸시 설정 복구 버그를 이슈로 등록'

# 기획 프로젝트에서 정책을 바꾸고 후속 이슈는 모바일 팀 저장소에 생성
python3 "$BLUE_RUNNER" workflow start policy-change --topic 환불 --publish-issue \
  --issue-project apps/mobile --task '환불 기한을 14일로 바꾸고 앱 반영 이슈도 만들어 줘'
```

**양식은 이슈 담당 프로젝트에 저장한다.** 예를 들어 “모바일 프로젝트의 이슈 제목에는 유형을 대괄호로 붙이고, 본문은 재현 절차와 완료 조건으로 나눠 줘. 라벨은 `team:mobile`과 `type:유형`으로 저장해 줘”라고 요청하거나, `apps/mobile/.blue-harness/issues.json`을 직접 편집한다. 백엔드 프로젝트는 자신의 경로에 다른 설정을 둘 수 있다.

```json
{
  "repository": "my-org/mobile",
  "instructions": ["재현 절차는 번호 목록으로 쓴다.", "기대 동작과 관찰 결과를 구분한다."],
  "title": "[{{kind}}] {{title}}",
  "body": "## 재현 절차\n{{steps}}\n\n## 완료 조건\n{{acceptance}}",
  "labels": ["team:mobile", "type:{{kind}}"]
}
```

- `{{kind}}`, `{{steps}}`, `{{acceptance}}`처럼 팀이 쓰는 필드를 자유롭게 추가한다. 초안 단계가 요청과 작업 근거로 값을 채운다. 필요한 값이 빠지면 게시 전에 해당 필드명을 알려 준다.
- `instructions`는 초안 에이전트가 따르는 작성 지침이다. 제목·본문·라벨의 형식은 게시 단계에서 실제 값으로 치환된다. 저장한 규칙은 해당 프로젝트의 다음 초안부터 사용한다. “이번 이슈만” 지정한 지시는 이번 초안에 적용한다. 팀에서 함께 사용할 설정과 템플릿은 대상 프로젝트의 Git에 포함해 공유할 수 있다.
- 긴 본문은 `body` 대신 `"body_template": "docs/issue-body.md"`로 관리할 수 있다. 경로는 이슈 담당 프로젝트 기준이며 파일의 Markdown과 줄바꿈을 유지한다.
- 설정 생략 시 제목은 `{{title}}`, 본문은 `{{body}}`, 기본 라벨은 빈 목록이다. 이번 요청에서 지정한 라벨은 기본 라벨에 추가된다. 게시 전에 대상 저장소에 각 라벨이 존재하는지 확인한다. `repository`를 생략하면 해당 프로젝트의 github.com `origin`을 사용한다.
- “초안만 작성해 줘”는 기존 흐름의 초안 단계에서 끝난다. “이슈도 등록해 줘”는 `--publish-issue`로 게시까지 수행한다. 같은 실행이 중단되면 원래 ID로 재개한다. 응답이 끊긴 경우 게시 시 본문 끝에 붙인 숨은 실행 표시로 기존 이슈를 찾아 번호·링크를 복구한다.
- Orca에서는 코디네이터가 초안 워커의 `fields`를 받아 같은 게시 명령을 호출한다. 재배정 때도 같은 Run과 논리적 이슈 식별자를 사용한다. 결과는 해당 Run에서, 로컬 CLI 결과는 `workflow status <실행 ID>`에서 확인한다.

## 세션 진입과 구현 중 정책 결정

현재 세션의 `orchestrate` 스킬이 일반 질문에 답하고, 새 작업은 필요한 역할로, 결정 답변은 원래 실행으로 보낸다. 분류가 필요한 새 업무에서만 라우터를 실행한다. Orca를 지정한 경우 같은 책임을 Orca 코디네이터가 맡는다.

구현·버그 수정 중 승인된 제품 정책 변경은 같은 실행에서 **정책 영향 분석 → 원본·인수 조건 수정 → 정책 리뷰 → 연결된 기존 이슈에 결정 댓글 → 원래 프로젝트에서 개발·리뷰·QA** 순서로 진행한다. 이슈가 없으면 정책 리뷰 후 구현으로 넘어간다. 확인이나 게시에 실패하면 실행 ID로 해당 단계부터 재개할 수 있다.

```sh
python3 "$BLUE_RUNNER" workflow start implementation --project apps/mobile --issue-url "$ISSUE_URL" --task '환불 처리 구현'
python3 "$BLUE_RUNNER" workflow resume "$RUN_ID" --approve --topic 환불 --policy-change --answer '구매 후 14일째까지 허용'
```

## PR 생성과 PR 리뷰

| 요청 | 실행과 결과 |
| --- | --- |
| “내 담당 이슈를 1차·2차로 정리해 줘” | `planner` + `issue-triage`가 GitHub 담당 이슈를 읽고 프로젝트의 분류 기준에 따라 목록과 근거를 반환한다. |
| “이슈 #42의 프론트엔드를 구현해 줘” | `deliver`의 구현 흐름에서 `preflight` + `impact-analysis`가 담당 범위와 화면 영향을 확인한다. 필요한 설계·계획·시안 단계를 거쳐 담당 구현 역할이 `implement-step`으로 수정한다. `reviewer` + `code-review`의 재작업 요청은 구현으로 돌아가고 `qa` + `qa-testing`이 결과를 검증한다. |
| “이슈 #43의 저장 오류를 고쳐 줘” | `bug-analysis` + `root-cause-analysis`가 실패 조건을 재현한다. 구현·로컬 리뷰 후 QA가 같은 조건으로 수정 결과를 비교한다. |
| “지금 작업한 변경분을 리뷰해 줘” | `reviewer` + `code-review`가 워크트리의 변경과 근거를 검토해 세션에 보고한다. |
| “PR 만들어 줘” | `pr-review` 스킬의 생성 경로가 기존 PR을 확인하거나 새로 열고, 해당 변경분과 일치하는 기존 작업 리뷰·QA 기록을 요약 댓글 한 건에 남긴다. 기록이 부족하면 그 사실을 표시한다. |
| “PR #57을 리뷰해 줘” | 대상 저장소의 열린 PR을 특정하고 `pr-reviewer` + `pr-review`가 해당 커밋의 전체 diff를 검토한다. 코디네이터가 커밋을 다시 확인해 GitHub에 한국어 요약·줄별 지적을 게시한 뒤 리뷰 링크를 반환한다. |
| “PR #57 리뷰 초안만 보여 줘” | 같은 PR 리뷰 에이전트가 검토하고 `--preview`로 세션에 결과를 표시한다. |

```sh
python3 "$BLUE_RUNNER" pr summarize "$PR_URL" --run-id "$RUN_ID"
python3 "$BLUE_RUNNER" pr review "$PR_URL" --runtime codex
python3 "$BLUE_RUNNER" pr review "$PR_URL" --runtime claude --preview
```

GitHub 게시에는 대상 저장소에 댓글을 쓸 수 있는 GitHub CLI 로그인이 필요하다. PR 댓글의 첫 줄은 **수정 필요**, **확인한 범위에서 문제 없음**, **추가 확인 필요** 중 하나다. 지적은 심각도순으로 정리하며 해당 코드 줄에서 발생 조건과 영향, 판단 근거, 수정 및 확인 방법을 읽을 수 있다. 마지막에 실제 확인한 범위와 미검증 항목을 표시한다.

프로젝트의 `REVIEW.md`, 기존 `roles.reviewer`와 PR 전용 `roles.pr-reviewer`, `skills.pr-review` 지침을 적용한다. 실행기는 이번 요청의 `--runtime`, `agents.pr-reviewer`, `agents.reviewer`, 현재 호스트, 프로젝트 기본값 순으로 선택한다.


플러그인이 활성화된 Orca 세션에서 “이슈 #6 구현해줘”처럼 요청하면 별도의 분배 지시 없이 필요한 역할을 배정한다. 새 탭을 열거나 단순 질문을 할 때는 Run을 만들지 않는다. 실제 Run과 Dispatch에 연결된 탭에 `[총괄] #6 상품 등록`, `[UI/UX 설계] #6 사진 첨부`, `[리뷰] #6 결제 검토`처럼 역할과 작업명을 표시한다. 전체 작업 지시와 시안 수정 의견은 총괄 탭에 전달한다. 한 탭을 여러 터미널이 공유하거나 배정이 만료되면 기존 제목을 유지한다.

진행 중인 `[백엔드] #4` 탭에서도 “별개로 #5 배송 조회를 구현해줘”라고 할 수 있다. 워커는 #4 작업을 유지하며 #5 담당 총괄을 찾는다. 새 작업이면 별도 총괄 탭이 열리고 그 탭에서 요청을 접수해 역할을 배정한다. 기존 총괄이 있으면 해당 Run의 수신함으로 전달한다. 완료된 탭은 기본적으로 남겨 두며, 총괄에게 “끝난 워커 탭만 닫아줘”라고 요청할 수 있다.

## 작업별 폴더와 병렬 UI 설계

사용하는 워크스페이스의 `.blue-harness/runtime/tasks/<실행 ID>/README.md`가 작업의 시작점이다. 담당 GitHub 이슈, 작업일지, 검토 보고서, 시안 판별 링크를 이곳에서 찾을 수 있다. 등록된 이슈는 같은 묶음 아래 `by-issue/<소유자>/<저장소>/<번호>/`에서도 실행별로 열 수 있다. `artifacts/`에는 그 작업의 로그·캡처를 두고, `ui/<판>/`에서는 승인용 `comparison.html`을 열어 해당 Figma 프레임으로 이동한다. Pen 모드의 과거 판은 `draft.pen`도 제공한다. 같은 Run을 재개하면 같은 폴더를 사용한다. 시안은 판별로 보존하며 기존 저장소의 파일과 위치를 연결해 중복 저장을 줄인다. 대시보드 작업 상세에도 폴더 경로가 표시된다.

**기본 디자인 도구는 로컬 HTML 스토리보드다.** Figma가 필요한 서비스는 작업용 Figma Design 파일 하나를 선택하고, 해당 프로젝트의 `.blue-harness.json`에 아래 두 값을 기존 `ui_review` 설정과 함께 저장한다. 여러 프로젝트가 서비스 하나를 구성하면 상위 워크스페이스에서 같은 파일을 지정할 수 있다. 별도 서비스를 운영하면 각 프로젝트 설정에서 링크를 바꾼다.

```json
{"ui_review": {"design_tool": "figma", "figma_file": "https://www.figma.com/design/YOUR_FILE_KEY/Service-UX"}}
```

서비스 파일 안의 **이슈 시안 → owner/repo#번호 → 실행·수정판 → 화면 상태** 순서로 찾는다. 이슈가 없어도 실행 ID로 추적한다. 새 이슈는 섹션 하나만 추가하고 같은 이슈의 재작업은 기존 섹션을 재사용한다. 완료한 섹션을 같은 파일의 `이슈 보관` 페이지로 옮겨도 다음 작업은 그 섹션을 다시 찾는다. 지난 판의 HTML은 로컬에 보관하고, `workflow design-master`의 승인 버전 이력에도 해당 Figma 프레임 링크를 남긴다. 파일이 지나치게 커지면 팀이 원하는 시점에 다음 작업 파일을 연결할 수 있다. 기존 HTML에 저장한 링크는 해당 판의 원래 파일을 가리킨다.

실행할 Codex·Claude Code에 [Figma 원격 MCP](https://developers.figma.com/docs/figma-mcp-server/remote-server-installation/)를 연결한다. 팀 파일 편집에는 Full 좌석과 파일 편집 권한이 필요하다. 설계 시작 시 하네스가 이슈 섹션을 브라우저에 열고 독립 UX 흐름별로 지정된 프레임 링크를 배정한다. 실제 Figma 내보내기와 기존 소스를 좌우 비교하는 로컬 HTML에서 승인한다. 선택 설정 `figma_runtimes`에 `["codex","claude"]`처럼 실행 슬롯을 지정할 수 있다. 파일 미지정 시에는 소스 기반 HTML, `design_tool: "pen"`이면 기존 로컬 Pen 편집 경로를 사용한다. 작업용 시안을 팀 공식 원본으로 반영하는 결정은 별도로 한다.



## 로컬 대시보드

작업한 워크스페이스에서 아래 명령을 실행하고 터미널에 표시된 주소를 연다. 기본 주소는 `http://127.0.0.1:8765/`다. 같은 컴퓨터에서만 접속할 수 있고 종료는 Ctrl+C다.

```sh
python3 "$BLUE_RUNNER" dashboard
# 다른 워크스페이스를 명시하거나 사용 가능한 포트를 자동 선택할 때
python3 "$BLUE_RUNNER" dashboard --workspace "/path/to/workspace" --port 0
```

| 메뉴 | 확인할 내용 |
| --- | --- |
| 오케스트레이션 (첫 화면) | 로컬 작업은 실제 단계 실행 순서, 각 시도의 시작·종료 시각과 검토 대상을 표시한다. 배정 관계를 펼치면 어느 조정자가 워커를 배정했는지 확인할 수 있다. Orca 작업은 보고된 Dispatch 관계로 표시한다. 15초 자동 갱신은 화면에서 끌 수 있다. |
| 작업 이력 | 작업명 한 줄을 클릭해 요청 원문과 실행 상세, Markdown 작업일지를 확인한다. 검색 기준은 통합 검색, 담당 이슈, 연결 이슈, 작업명 중에서 선택한다. 통합 검색은 원문·실행 ID도 찾는다. `3`, `#3`, `owner/repo#3`, GitHub 이슈 URL은 표의 **담당 이슈**와 정확히 일치하는 작업을 찾는다. 담당 이슈는 실행에 연결한 이슈이며, 이슈 생성 작업에서는 발행 결과를 사용한다. 연결 정보가 없는 기록은 `—`로 표시한다. 상태·출처 필터를 함께 적용할 수 있다. |
| 에이전트 로그 | 역할, 스킬, 실행기, 워커 종류, 브랜치, 도구 호출과 실행별 상세. 출처를 바꾸면 로컬 하네스의 에이전트 기록을 조회한다. |
| MCP 연결 | 로컬 하네스 클라이언트의 생존 신호·최근 호출 시각, 워커가 관측한 서버·도구 사용 이력. |
| 데이터 원본 | 실제 SQLite 경로, 조회 상태, 현재 폴더 아래 등록된 하네스 프로젝트. |

Blue Harness 기록은 워크스페이스의 `.blue-harness/runtime/workflows.sqlite3`에서 읽는다. 로컬 `harness`(ai-dev-kit)가 설치된 컴퓨터에서는 `$HARNESS_HOME/harness.sqlite`도 읽는다. 기본 위치는 `~/.local/state/ai-dev-kit/harness.sqlite`다. 두 DB 모두 읽기 전용으로 열며 현재 워크스페이스 및 하위 등록 프로젝트로 범위를 제한한다. 다른 워크스페이스의 기록은 `--workspace`로 해당 폴더를 지정해 조회한다.

이슈 간 관계는 워크스페이스에 한 번 등록하면 같은 담당 이슈의 기존·신규 실행에 함께 적용된다. `python3 "$BLUE_RUNNER" workflow issue-link <상위 이슈 URL> subissue <하위 이슈 URL>`로 부모·자식을, `related`로 양방향 관련 이슈를 기록한다. 같은 명령에 `--remove`를 붙이면 관계를 해제한다. 연결 이슈 검색은 등록한 직접 관계를 양방향으로 조회한다. 관계는 로컬 SQLite에 저장한다.

실행 중 에이전트 카드는 워크스페이스 전체의 실행 중 워커와 선택한 실행의 워커 수를 함께 표시한다. 로컬 단계가 차단됐거나 결정을 기다리거나 수정을 요청했으면 단계 실행 순서와 에이전트 현황에서 사유를 확인한다. 재개한 단계에서는 기록된 재개 근거를 펼칠 수 있다.

MCP 클라이언트는 종료되지 않았고 최근 45초 안에 생존 신호를 보낸 연결을 표시한다. Blue Harness 도구 호출 이력은 호스트의 관찰 훅에서 받은 호출 요청이다. 호출 인자와 반환 본문은 저장하지 않는다. 작업 이력에서 작업명을 누르면 실제 배정·정책 변경·인계 트리, 이슈 링크 및 단계별 검증 결과를 볼 수 있다. SQLite 없이 보관한 Markdown 작업일지도 열 수 있다.

프로젝트 구성 메뉴에는 발견된 폴더 지침, 에이전트·스킬, 훅, GitHub 이슈·라벨, CI·PR 규칙이 표시된다. 역할과 라벨은 한국어 이름·용도로 검색할 수 있고, 훅은 실행 시점과 적용 대상을 확인할 수 있다. 폴더 지침은 ‘적용 폴더’에 상대 경로를 입력해 상위 폴더부터 해당 폴더까지 좁힐 수 있다. 조건부 규칙은 파일에 지정된 매칭 조건도 확인한다. 전체 init은 GitHub CLI로 원본 저장소의 라벨과 최근 이슈 30건을 읽으며, `init --scan-only --github`로 같은 조회를 갱신한다. 오프라인 스캔은 마지막 조회 자료와 시각을 보존한다.

구현 전 점검은 기존 계약과 설계·계획의 공백을 확인한다. 설계가 필요하면 architect가 API·상태 전이·실패 경로를 설계하고 planner가 검증 가능한 구현 스텝을 정리한다. 설계가 충분하면 계획만 작성하거나 바로 구현할 수 있다. 로컬 구현 계획은 실행 상세와 작업일지에 표시한다. 팀의 정책·기획 원본은 소유 프로젝트에서 변경하고, 팀 공유 요청은 그 저장소의 GitHub 이슈·PR 절차로 인계한다.

## 에이전트 회고

UI/UX, 기획·설계, 백엔드, 웹, 앱을 포함한 각 역할은 관찰한 문제의 **증상·원인·근거·다음 예방 검사**를 남길 수 있다. 시안 수정 의견과 리뷰 재작업 사유는 자동 기록된다. 작업 중이나 종료 후에도 세션에 피드백을 주거나 `workflow feedback <실행 ID> --role frontend --note "좁은 화면에서 오류 안내가 버튼과 겹침"`으로 추가할 수 있다.

후속 워커는 같은 프로젝트와 담당 역할의 검토 대기 피드백 및 채택한 교훈을 각각 최대 세 개 받는다. 원인과 근거를 확인한 교훈은 후보로 저장된다. 개발자가 `workflow knowledge accept <교훈 ID> --project <경로>`로 채택하면 다음 워커가 예방 검사를 적용하고 실제 검사 결과나 재발 근거를 기록할 수 있다. 같은 예방 검사는 발생한 실행마다 근거를 연결한다.

대시보드 **에이전트 회고·안티패턴**에서 역할별 교훈과 검사·재발 횟수를 보고, **작업 보고서 → 에이전트 회고**에서 해당 실행의 피드백과 근거를 읽는다. 관찰이나 검증 기록이 있는 실행에만 회고 HTML을 만든다. 진행 중인 작업도 `workflow retrospective <실행 ID>`로 조회할 수 있다.

## 다른 세션에서 같은 이슈 이어가기

같은 워크스페이스에서는 담당 이슈의 저장소와 번호로 이전 작업을 찾는다. 예를 들어 `workflow continue-issue https://github.com/TEAM/REPO/issues/42`로 원래 Run ID, 마지막 단계와 작업 위치를 확인하고 중단된 단계를 이어간다. `workflow start ... --issue-url <URL>`도 먼저 기존 작업을 조회한다.

| 발견한 상태 | 동작 |
|---|---|
| 로컬 실행 중단 | 같은 실행기와 작업 트리에서 남은 단계부터 진행한다. 진행 중이던 단계는 기존 변경을 확인한 뒤 다시 수행한다. |
| 워커 실행 중 또는 승인 대기 | 실행 상태 또는 같은 질문과 요청 ID를 반환한다. |
| 실패·환경 차단 | 원인을 보여준다. 해소 근거를 기존 실행의 resume에 전달한다. |
| Orca 실행 | 기록된 Run ID로 실제 Run·Task·Dispatch를 확인하고 연결한다. Orca 세션에서 기존 로컬 작업을 발견하면 원래 로컬 실행을 제어한다. |
| 여러 후보 또는 담당 범위 변경 | 목록에서 선택한 뒤 `continue-issue <URL> --run-id <ID>`로 연결한다. 별도 범위를 의도적으로 시작할 때는 `start ... --separate-run`을 쓴다. |

조회만 할 때는 `workflow issue-context <URL>`을 사용한다. 별도 워크트리에서는 `workflow --workspace <원래 워크스페이스> issue-context <URL>`로 같은 로컬 기록을 지정한다.

## 독립 이슈 병렬 작업과 공용 QA

독립 이슈는 각각의 Run에서 `--worktree`로 실행한다. 자동 분류는 읽기 잠금을 공유하고, 구현·리뷰·QA는 해당 Run의 변경분을 순서대로 사용한다. 같은 정책 원본이나 아직 확정되지 않은 계약을 수정하는 작업은 선행 변경이 확인된 뒤 시작한다.

공용 테스트 서버를 사용하는 로컬 Run에는 예를 들어 `workflow start bug-fix --task '결제 취소 오류' --worktree --qa-resource payments-dev`처럼 이름을 지정한다. 같은 워크스페이스에서 같은 이름을 지정한 Run은 QA 단계에 들어갈 때 차례를 기다리며, 대기와 환경 확보를 작업일지에 남긴다. 별도 테스트 환경은 다른 이름을 쓸 수 있다. Orca 세션에서는 코디네이터가 공용 환경의 QA Dispatch 순서를 관리한다.

`init --scan-only`는 프로젝트별 `conventions`에 기존 AI 지침, 기여 가이드, 이슈·PR 템플릿과 CI 파일 경로를 기록한다. 중첩 패키지는 소유 저장소의 경로를 상속한다. 로컬 워커와 Orca brief가 같은 프로젝트 근거를 받는다.

## 터미널에서 진행 상황과 작업일지 보기

로컬 워크플로우는 실행을 시작하면 `.blue-harness/runtime/journals/<실행 ID>.md`를 만들고, 결정 대기·정책 승인·원본 수정·리뷰·구현 재배정·종료 때 같은 파일을 갱신한다. 실행 결과의 `journal_path`로 열 수 있다. 원본 기록은 SQLite에 있으며 문서는 재생성할 수 있다. Orca에서는 같은 Run으로 보고한 배정·진행 기록이 한 파일에 모인다.

```sh
# 이전 실행도 기록된 내용으로 문서를 만들고 절대 경로를 출력한다.
python3 "$BLUE_RUNNER" workflow journal "$RUN_ID" --save

# 해당 실행의 기존 이슈에서 실제로 발생한 GitHub 라벨 추가·제거 기록을 연결한다.
python3 "$BLUE_RUNNER" workflow issue-event "$RUN_ID" --issue-url "$ISSUE_URL" --label-event-id "$EVENT_ID"
```

정책 복귀 과정에서 게시한 이슈 댓글과 신규 이슈에 적용한 라벨은 자동으로 기록된다. 다른 도구에서 수행한 작업은 댓글 ID(`--comment-id`) 또는 라벨 이벤트 ID로 연결하면 GitHub에서 이슈·작업자·시간을 확인해 기록한다. 이 명령은 GitHub를 조회하며, 같은 이벤트를 다시 연결해도 한 번만 기록한다.

세션에서 **“Blue Harness로 방금 실행한 작업일지를 보여 줘”**라고 요청하거나 Claude Code에서 `/blue-harness:activity`를 호출한다. 설치된 스킬이 실행 기록을 조회한다. 별도 터미널에서 직접 보려면 **작업할 워크스페이스**에서 아래처럼 실행한다. `BLUE_RUNNER`는 설치된 플러그인의 `scripts/blue.py` 절대 경로다. “이 프로젝트의 실시간 관찰 명령을 경로까지 알려 줘”라고 요청해도 된다.

```sh
# 작업을 시작하기 전에 별도 터미널에서 켜 두면 이후 모든 실행의 단계가 표시된다.
python3 "$BLUE_RUNNER" workflow watch --follow

# 가장 최근 이벤트가 속한 작업의 일지. ID를 주면 해당 실행만 조회한다.
python3 "$BLUE_RUNNER" workflow journal
python3 "$BLUE_RUNNER" workflow journal "$RUN_ID"
```

관찰 로그는 현지 시각, 워크플로우 이름, 실행 ID, 현재 단계를 표시한다. 배정 시에는 담당 에이전트와 스킬의 한국어 이름, 원래 식별자, 실행기, 스킬 설명도 함께 표시한다. 예를 들어 정책 변경의 첫 단계에는 `기획·명세 에이전트 (specification) · 영향 분석 스킬 (impact-analysis)`이 표시된다.

각 배정에는 워커 ID, 담당 작업, 작업 폴더, Git 브랜치와 기본·별도 워크트리 구분이 표시된다. CLI 워커는 하네스가 띄운 별도 프로세스다. 호스트의 서브에이전트 훅이 활성화된 경우 네이티브 서브에이전트의 시작·종료 및 호스트가 식별자를 제공한 도구 호출도 기록된다. 파일 도구는 대상 경로를, 셸 도구는 호출 종류를 표시한다. 일반 세션의 서브에이전트 기록은 초기화했거나 관찰 DB가 있는 프로젝트에서 `session:<세션 ID>`로 조회할 수 있다. Orca 워커의 경로와 중간 작업은 코디네이터가 실제 배정을 확인하고 전달한 정보로 표시한다. 별도 터미널에서 `python3 "$BLUE_RUNNER" workflow watch --follow <실행 ID>`로 한 실행의 기존 기록과 새 이벤트만 볼 수 있다. 출력된 워커 ID로 좁히려면 `--worker <워커 ID>`를 붙인다.

로컬 워크플로우 일지는 실행 순서, 실제 배정된 역할·스킬·실행기, 생략·재작업, 저장된 단계 결과와 QA 근거를 보여 준다. 필요할 때 `workflow journal "$RUN_ID" > 작업일지.md`로 새 파일에 저장할 수 있다. `run`으로 위임한 단일 역할은 `role:<ID>`로 호출·종료를, Orca는 코디네이터가 확인해 보낸 전환을 `orca:<Run ID>`로 기록한다. 세션이 도구 출력을 접거나 완료 후에 표시해도 별도 관찰 터미널에는 새 이벤트가 들어온다. 일반 채팅이나 현재 세션 안에서 직접 수행한 작업은 워크플로우 이력에 나타나지 않을 수 있다.

## 독립 CLI에서 실행하고 관찰하기

```sh
python3 "$BLUE_RUNNER" workflow list
python3 "$BLUE_RUNNER" workflow notify on
python3 "$BLUE_RUNNER" workflow start policy-change --topic REFUND-01 --task '환불 기간을 14일로 변경'
```

실행 터미널에는 `오케스트레이터 → specification | impact | 스킬 impact-analysis | claude`처럼 단계 전환이 표시된다. macOS에서 `notify on`을 켜면 같은 전환을 시스템 알림으로 요청한다. 배너 표시는 macOS 알림 설정을 따른다. `notify off`로 끈다. 다른 터미널에서 아래 명령으로 로컬 실행을 관찰한다.

```sh
python3 "$BLUE_RUNNER" workflow status
python3 "$BLUE_RUNNER" workflow watch <실행ID>
python3 "$BLUE_RUNNER" workflow status <실행ID>
python3 "$BLUE_RUNNER" workflow resume <실행ID> --answer '대표만 허용하기로 승인' --approve
python3 "$BLUE_RUNNER" workflow cancel <실행ID> --reason '정책 변경 철회'
```

실행 상태·결정·단계별 근거는 해당 워크스페이스의 `.blue-harness/runtime/workflows.sqlite3`에 저장한다. 모델 응답 오류나 검사 차단은 원인을 확인한 후 같은 ID로 재개한다. 리뷰와 QA의 재작업은 최대 세 번 자동으로 돌아간다. 한도에 도달하거나 제품 결정을 기다리면 질문을 만든다. **질문 전달 대기**는 질문 생성, **사람 승인 요청**은 실제 터미널 입력 대기 또는 호스트의 질문 표시 확인을 뜻한다. 조정자는 요청 후 사용자가 답할 때까지 기다리고, 그 답을 같은 실행의 `resume --approve --answer`로 기록한다. QA 통과에는 실행 근거가 필요하다. 실행 중 프로세스가 종료되면 status에서 중단 상태를 확인하고 실제 변경과 남은 프로세스를 확인한 뒤 재개한다. ID를 준 기본 watch는 로컬 실행이 종료·대기하면 끝난다. --follow는 계속 관찰한다. Orca로 지시한 작업의 진행은 Orca에서 본다. orca-workflow 코디네이터는 확인한 Dispatch 전환을 `workflow announce`로 전달해 같은 터미널 표시와 선택적 macOS 알림을 사용한다. 알림 명령은 워커를 실행하거나 Orca 상태를 변경하지 않는다.

| 워크플로우 | 로컬 실행 단계 |
| --- | --- |
| issue-create | 프로젝트 양식으로 초안 작성 → GitHub 이슈 생성 → 번호·URL 반환 |
| feature-request | 영향 분석, 요구사항·조건부 설계, 계획, 문서 리뷰, 이슈 초안 |
| policy-change | 원본·영향 분석, 정책 반영, 조건부 설계, 인수 조건, 조건부 계획, 리뷰, 이슈 초안 |
| technical-change | 기술 영향 분석, 설계 반영, 리뷰, 후속 작업 초안 |
| implementation | 구현 전 점검, 조건부 기술 설계·화면 시안 승인·구현 계획, 구현, 리뷰, QA |
| ui-review | 실제 화면과 상태별 시안 비교 → 독립 UI/UX 검증·재작업 → 사용자 승인 또는 수정 → 기존 팀 시안이 있을 때 반영 여부 선택 |
| bug-fix | 재현 후 implementation 단계 실행 |
| decision-resolution | 선택지 분석, 사용자 결정 대기, 같은 실행에서 policy-change 단계 진행 |
| recovery | 중단된 실행의 코드·문서 상태 확인, 원래 실행을 위한 재개 계획 |

`workflow start auto --task '...'`는 router 에이전트로 업무를 분류한다. 명확한 업무는 이름을 직접 지정할 수 있다. 구현·기획 작업에는 `--project`로 대상 프로젝트 상대 경로를 지정한다. `--worktree`는 명시적으로 요청할 때 해당 저장소의 현재 커밋에서 별도 로컬 브랜치와 worktree를 만든다. 기존 미커밋 작업이 필요하면 현재 경로에서 실행한다. 이슈 게시 요청은 GitHub 이슈 생성과 번호·링크 반환까지 수행한다. PR 병합, 배포, Discord, 상시 스케줄러는 별도 운영 연동 범위다.

### 프로젝트별 스타일 가이드

`init`은 프로젝트 경계를 기준으로 스타일 문서, 디자인 토큰, 테마, 컴포넌트 스타일을 조사한다. 공용 기획 저장소의 가이드는 실제로 사용하는 앱의 `ownership.json` 프로젝트 항목에 스타일 가이드 문서로 연결할 수 있다. **대시보드 → 스타일 가이드**에서 프로젝트를 찾아 개발자 편집 경로와 근거를 확인한다.

| 로컬 파일 | 관리 방식 |
| --- | --- |
| `reference.md` | 스캔 시 실제 파일·값과 공통 지침을 갱신한다. |
| `project.md` | 전체 init의 분석 에이전트가 화면 역할별 토큰·사용 사례를 정리한다. |
| `guide.md` | 개발자가 버튼·문구·간격 규칙과 화면별 예외를 편집한다. 재초기화해도 보존한다. |

예를 들어 “모바일 오류 안내는 입력 바로 아래에 두고 이 폼의 필드 간격 토큰을 적용한다”를 해당 앱의 `guide.md`에 기록한다. 다음 시안과 독립 검증에 같은 가이드 판을 전달한다. 검증 에이전트는 모든 상태를 열어 축별 정렬, 텍스트, 간격, 터치 영역과 흐름을 비교하고, 유사 서비스의 관찰 근거와 상태별 수정 지시를 남긴다. 설계자가 수정하면 새 판을 검증한다. 사용자 승인은 검증 통과 후에 받는다.

### 화면 시안 승인과 이슈별 보관

기존 스타일 가이드·컴포넌트·UX 패턴으로 결과가 명확하고 동작·상태·권한·오류·이동 흐름이 그대로인 표현 변경에는 기본 `existing-ux-pattern` 승인 규칙을 적용한다. 구현 전 점검에서 실제 근거 파일과 확인 기준을 지정하면 스토리보드를 생략하고 구현 후 QA가 동일한 조건의 전후 화면을 대조한다. 프로젝트의 `preapproved_rules`를 명시하면 해당 팀의 승인 규칙을 우선한다.

기존 사용자 동작을 바꾸거나 새 화면을 만드는 구현·버그 작업은 UI/UX 설계 에이전트가 실제 소스의 화면과 변경 시안을 나란히 담은 로컬 HTML을 만든다. 실행 캡처가 어려운 웹 화면은 기존 HTML·CSS 또는 실제 컴포넌트의 정적 렌더링을 사용한다. 신규 화면은 디자인 가이드와 주변 화면에 맞춘다. 변경 위치는 빨간 테두리로 표시하며, 행동·오류·취소·다음 화면을 상태별로 따라갈 수 있다. 시안만 검토할 때도 같은 절차를 쓴다.

```sh
python3 "$BLUE_RUNNER" workflow start ui-review --project app --issue-url https://github.com/OWNER/REPO/issues/123 --task '사진 등록 흐름 검토'
python3 "$BLUE_RUNNER" workflow ui-reviews --issue 'OWNER/REPO#123'
```

각 판은 워크스페이스의 `.blue-harness/runtime/ui-reviews/` 아래 `comparison.html`로 보존한다. **대시보드 → 화면 시안**에서 담당 이슈 번호를 검색하면 이전 판과 승인 상태까지 볼 수 있다. 새 판에 대한 사용자 승인 후, 현재 작업에 해당하는 기존 팀 시안 파일이 있으면 대상 경로를 제시하고 반영 여부를 따로 묻는다. **반영**을 선택하면 팀 원본의 작업 사본에 변경안을 만든다. **건너뛰기**는 보류 기록으로 남긴다. 원본 반영은 아래의 팀 시안 검토 절차를 따른다.

### 구성요소

대시보드의 **시스템 → 하네스 구성요소** 메뉴에서 설치된 플러그인의 에이전트, 스킬, 워크플로우, 훅, 스크립트를 이름과 설명으로 검색할 수 있다. 워크플로우의 **단계 보기**를 펼치면 포함된 하위 흐름까지 실행 순서대로 담당 에이전트와 스킬을 확인할 수 있다.

업무 역할은 router, specification, architect, planner, preflight, bug-analysis, ui-ux, developer, reviewer, qa이며, 정책 원본 편집 전용 policy와 기존 단일 역할 implementer도 제공한다. 역할별 CLI는 `.blue-harness.json`의 agents에 지정한다. 워크플로우 정의는 [workflows](plugins/blue-harness/workflows), 역할 원본은 [agents](plugins/blue-harness/agents), 단계별 절차와 호출 진입점은 [skills](plugins/blue-harness/skills)에 있다. 배포에는 Python 표준 라이브러리가 바로 읽을 수 있는 JSON 워크플로우를 사용한다.

## 프로젝트별 실행기

작업할 Git 프로젝트 루트의 `.blue-harness.json`에서 설정한다. 워크스페이스 전체의 정책 실행기는 공통 상위 폴더의 파일에 `"agents": {"policy": "codex"}`처럼 지정한다. 팀에서 같은 배치를 쓰려면 이 파일을 해당 프로젝트의 버전 관리에 포함한다.

```json
{
  "primary": "claude",
  "agents": {"reviewer": "codex"}
}
```

`primary`는 하네스의 `start`가 여는 실행기다. 생략하면 Claude Code를 연다. 역할을 수행할 때에는 이번 요청의 `--runtime`, 해당 역할의 `agents` 값, 현재 대화의 실행기(`--host`), `primary` 순으로 선택한다. 위 설정으로 Claude Code에서 시작하면 계획과 구현은 Claude Code가 맡고 리뷰는 Codex가 맡는다. `primary`와 `reviewer`의 값을 바꾸면 반대로 동작한다. 이미 열어 둔 대화의 호스트는 그 대화를 연 CLI다.

터미널에서 직접 사용할 때는 압축을 푼 디렉터리에서 먼저 경로를 잡는다.

```sh
BLUE_RUNNER="$PWD/plugins/blue-harness/scripts/blue.py"
```

그 다음 **작업할 Git 프로젝트로 이동해서** 실행한다.

```sh
python3 "$BLUE_RUNNER" start
python3 "$BLUE_RUNNER" start --runtime codex
python3 "$BLUE_RUNNER" resolve reviewer --host claude
python3 "$BLUE_RUNNER" run reviewer --runtime codex --task 'HEAD와 작업 트리를 비교해 회귀를 검토해줘'
```

각 `start` 명령은 선택한 대화를 연다. `run`은 한 역할을 별도 CLI 프로세스로 실행하고 결과와 종료 코드를 돌려준다. 대상 CLI의 권한 및 인증 설정을 사용한다. 검토와 계획에는 Codex의 read-only 샌드박스 또는 Claude Code의 plan 모드를 사용한다. 작업을 위임하면 지정한 도구의 모델 서비스가 해당 작업을 처리한다. 인증이나 권한 문제로 실패하면 원인을 해결하고 해당 단계부터 다시 실행한다.

## 공통 지침과 네이티브 에이전트

- [공통 AGENTS.md](plugins/blue-harness/AGENTS.md)는 새 세션의 훅과 위임 작업에 쓰인다. 기존 `harness` CLI가 있는 프로젝트에서는 `harness context` 결과를 활용한다. 다른 컴퓨터에서는 프로젝트 지침과 CI 설정에서 문서와 검증 명령을 찾는다.
- [에이전트 정의](plugins/blue-harness/agents)는 두 실행기가 공유한다. Claude Code에서는 플러그인 에이전트로 바로 표시된다. Codex의 네이티브 목록에도 필요하면 대상 프로젝트에서 `python3 "$BLUE_RUNNER" register-codex`를 실행하고 새 세션을 연다. 등록된 각 역할에 대해 `.codex/agents/blue_*.toml`이 생성된다. 동일한 파일은 건너뛰고 내용이 다른 기존 파일은 충돌 경로를 표시한다. 이전 버전에서 직접 등록한 TOML도 이 보호를 받는다. 업그레이드 시 별도의 빈 Git 프로젝트에서 새 정의를 생성해 기존 TOML과 비교하고, 프로젝트에서 추가한 지침을 보존해 반영한다.
- 네이티브 에이전트 이름을 직접 호출하면 현재 호스트가 실행한다. 프로젝트의 역할별 실행기 배치를 적용하려면 [deliver 워크플로우](plugins/blue-harness/skills/deliver/SKILL.md), [route 스킬](plugins/blue-harness/skills/route/SKILL.md) 또는 `run`을 사용한다.

## 검증

`python3 -m unittest discover -s tests`는 임시 Git 프로젝트에서 실행기 선택, 실제 자식 프로세스로의 인자·입력 전달, 실패 전파, 에이전트 등록 시 충돌 보존을 검사한다. 워크플로우의 분기·재개·검토 및 QA, 단계 관찰, Orca 워커 지침 생성도 검증한다. 테스트에서는 모델과 macOS 알림 발송기를 로컬 대역으로 대체한다. 매니페스트는 `claude plugin validate --strict .` 및 `claude plugin validate --strict plugins/blue-harness`로 검사한다.

새 화면 비교서는 프로젝트 원본에 근거해 PC 웹·모바일 웹·앱의 적용 여부를 밝힌다. 기본적으로 변경 대상 플랫폼을 렌더링한다. 실행에 `--surface-mode all`을 주면 세 플랫폼을 모두 렌더링하고 미출시 플랫폼은 제안 전용으로 표시한다. 독립 검증자는 행동 위계, 실제 배치와 조작 결과를 상태별로 기록한다. 배치 결함이 남으면 시안을 설계자에게 돌려보낸다. 프로젝트 가이드에서 정하지 않은 행동 그룹·간격은 플러그인의 [디자인 기본 기준](plugins/blue-harness/references/design-baseline.md)을 따른다.

수정 시안은 첫 판의 독립 검증 기록을 이어받는다. 하네스가 모든 캡처와 전이 링크를 검사하고 독립 검증자에게 변경한 상태, 이전 지적, 들어오고 나가는 인접 상태를 배정한다. 상태별 보고서는 직접 점검한 항목과 이전 판에서 이어받은 근거를 표시한다. 원본이나 가이드가 달라졌거나 이전 검증 자료가 없는 경우 전체 검증한다. 브라우저 실행이 제한되면 해당 판의 실제 캡처와 행동 기록을 활용하고, 근거가 부족한 동작을 표시한다.

## 이슈별 담당 범위와 검증 보고서

담당 범위는 실행마다 결정한다. 예를 들어 `workflow start implementation --project web --issue-url <URL> --role frontend --task "웹 담당 구현"`은 확정된 API를 소비하는 웹 작업을 배정한다. 풀스택 담당이면 `--role all`을 사용한다. 실제로 변경할 역할만 배정하며, 역할을 생략하면 이슈 라벨·이번 요청·프로젝트 규칙을 확인한다. 프로젝트 고유 라벨은 소유 프로젝트의 `.blue-harness/role-labels.json`에 `{"team:web":"frontend","server":"backend","iOS":"app"}`처럼 연결한다. 기본 매핑을 끄는 값은 `null`이다.

계약과 독립적인 파일 범위가 확정되면 백엔드는 화면 검토와 동시에 작업할 수 있다. 시안 검토 대상으로 분류된 웹·앱 구현은 해당 판의 사용자 승인 후 시작한다. 예를 들어 웹 프론트엔드만 맡은 경우에도 목록 필터와 CSV 다운로드가 독립된 파일·검증 사례를 가지면 각각 다른 프론트엔드 워커가 맡을 수 있다. 하네스는 최대 세 작업을 동시에 배정하고 구현 합류 중 먼저 도착한 차단·결정 요청을 표시한다. 모든 작업이 성공하면 원본 변경 충돌을 검사하고 합류해 통합 리뷰·QA를 진행한다. 담당 범위가 겹치거나 변경이 작은 작업은 한 워커가 처리한다.

대시보드 **작업 보고서**에서 버그의 수정 전후 관찰값과 리뷰·QA 보고서를, **화면 시안**에서 이슈별 시안과 승인 이력을 확인할 수 있다. 저장 위치와 과거 이력 변환 방법은 [로컬 저장 구조](STORAGE.md)에 있다.

### 개인용 Pen 전체 시안과 팀 시안 동기화

워크스페이스의 `.blue-harness/runtime/design-master/service.pen`을 Pen에서 열면 화면별 고유 ID, 현재 버전, 변경자와 변경 시각이 화면 위에 표시된다. 로컬 승인판은 선택된 플랫폼의 UX 상태를 나란히 표시하고 동작과 도착 상태를 기록한다. 사용자 승인이 끝난 비교 HTML에서 화면을 가져온다. 로컬 승인자는 승인 명령을 실행한 OS 계정이다. 이슈, 실행 ID와 승인판 SHA-256은 버전 이력에 남는다. 기존 형식의 비교 HTML은 원래 이슈의 시안 이력에서 확인할 수 있다.

개발자가 세션에 **“기획 저장소의 design 폴더를 내 전체 시안에 연결해 줘”**라고 경로를 알려주면 아래 명령으로 등록한다. 연결한 .pen 원본은 실제 Pen 프레임을, PNG는 원본 픽셀을 사용한다. 정적 HTML은 연결된 CSS·이미지를 포함해 Chrome으로 렌더링한다. 일반 HTML의 기본 뷰포트는 1440×900이며 `--viewport 390 844`처럼 변경할 수 있다. Blue Harness 비교 HTML은 자체 뷰포트와 상태 전이를 유지한다. .pen의 상대 자산은 시안 전용 폴더 전체를 연결하거나 파일 옆의 자산 폴더를 `--assets`로 지정한다. 폴더 안에 여러 형식이 있으면 .pen, HTML, PNG 순서로 화면 원본 형식을 선택한다. 개별 파일을 지정하면 그 파일을 사용한다.

```sh
python3 "$BLUE_RUNNER" workflow design-link ../planning/design
python3 "$BLUE_RUNNER" workflow design-sync
python3 "$BLUE_RUNNER" workflow design-master
python3 "$BLUE_RUNNER" workflow design-unlink <연결-ID>
```

- Git 추적 브랜치가 있으면 연결 시점의 원격 브랜치를 읽는다. 동료의 커밋을 가져와도 현재 브랜치와 작업 파일은 그대로 사용할 수 있다. 화면별 버전에는 원본 파일 또는 관련 자산의 Git 커밋 작성자와 커밋을 기록한다. 개별 레이어 편집자까지 식별하는 정보는 Git 파일 이력에 없다. 추적 브랜치가 없거나 `--local`을 주면 현재 파일을 읽고, 미커밋 변경은 작성자 미확인으로 표시한다.
- macOS launchd와 Linux 사용자 systemd가 매일 현지 시각 오전 10시에 연결 원본을 확인한다. `--manual`은 해당 연결을 수동 갱신으로 등록한다. 원격 접근·Pen 내보내기 실패 시 직전 시안을 보존하며, 상태와 오류는 `workflow design-master`에서 확인한다. 네이티브 .pen 가져오기는 macOS Pen Desktop에서 연결한 파일의 복사본을 열고 단일 캔버스의 화면 프레임을 내보낸다. 변경분을 읽을 때 Pen 창이 표시될 수 있다. Linux에서도 PNG 원본을 동기화할 수 있다. 승인 HTML을 PNG로 렌더링하는 경우 Chrome 또는 Chromium이 필요하다.
- 팀 원본과 개인 승인판은 각각의 출처와 버전을 유지한다. 승인판의 Pen 갱신은 백그라운드에서 수행한다. `design-master`는 상태를 조회하고 `design-sync`는 실패한 변환을 재시도한다. `service.pen`은 같은 폴더의 `atlas.js`와 `assets/`를 사용하며, 전체 이력은 `index.json`에서 확인한다. 이 폴더는 각 사용자의 로컬 Git 제외 영역에 있다.

### UI 변경 규모와 공유 시안 운영

| 변경 | 이슈와 검토 순서 |
|---|---|
| 문구·간격 등 사전 승인한 표현 변경 | 구현 이슈에서 기준 소스 고정 → 실제 구현 → QA가 같은 조건의 전후 화면 검증. 적용할 승인 규칙 또는 실제 원본 근거가 없으면 상호작용 검토로 올린다. |
| 기존 화면의 동작·오류·복구 변경 | 같은 이슈에서 영향받는 화면을 비교하고 독립 검증과 사람 승인 후 구현한다. |
| 신규 화면·여러 화면에 걸친 기능 | 사용자 과업과 이동 경로를 먼저 설계하고 시안·검증·승인을 거친다. |
| 정책이 미정이거나 여러 팀이 공유하는 흐름 | 별도 UX 이슈에서 `workflow start ui-review --ui-level discovery`로 합의할 수 있다. 구현 이슈는 `--design-run <실행 ID> --design-revision <승인판 SHA-256>`으로 같은 프로젝트의 승인판을 인계받는다. |

실행에 `--team-screen <팀 화면 ID>`를 주면 시작 당시의 버전을 고정한다. `workflow design-changes <실행 ID>`는 최근 동기화한 판과 다른 상태·이동 경로 및 재검사 항목을 보여준다. 새 버전을 채택할 때는 시안 승인 질문의 `resume --revise`에 `--adopt-screen '<팀 화면 ID>@<버전>'`을 함께 준다. 업데이트 전 시작한 실행은 저장된 단계로 이어간다.

**공유 시안 수정**은 별도 결정이다. 대시보드 **화면 시안 → 팀 시안 반영 이력**에서 실제 원본과 제안을 열어 보고, CLI의 `workflow design-review <실행 ID> --revision <SHA-256>`에서 검토 의견과 결정을 남긴다. 원본·승인판·제안 파일이 달라지면 새 제안을 검토해야 한다. 보류한 작업은 `workflow design-inbox`에서 다시 찾을 수 있다. 필요하면 `design-stage <실행 ID> --revision <SHA> --target <팀 시안 경로>`로 작업 사본을 준비하고, 그 사본을 수정한 뒤 `design-propose <실행 ID> --revision <SHA>`로 새 변경안을 보관한다.

프로젝트의 `.blue-harness.json`에 다음처럼 화면의 코드와 시안 경로를 등록할 수 있다. `code`는 해당 프로젝트 기준 Git glob, `design`은 초기화한 워크스페이스 기준 상대 경로다.

```json
{
  "ui_review": {
    "surface_mode": "affected",
    "preapproved_rules": {"form-gap": "기존 폼의 필드 간격을 승인된 간격 토큰으로 정렬한다"},
    "ui_paths": ["src/checkout/**", "src/screens/**"],
    "mappings": [{"screen_id": "checkout", "code": ["src/checkout/**"], "design": "spec/mockups/checkout.pen"}],
    "team_delivery": "pull-request"
  }
}
```

- `pull-request`는 검토용 파일과 팀 PR 인계 결정을 제공한다. 팀원은 확인한 변경으로 시안 저장소에서 PR을 제출한다. GitHub에서 독립 승인을 강제하려면 해당 경로의 CODEOWNERS, 필수 코드 소유자 리뷰, 새 커밋 시 기존 승인 취소를 설정한다. 기본값 `local-review`에서는 브라우저에서 파일의 실제 차이를 검토하고 체크아웃에 반영한 뒤 팀의 Git 절차를 따른다.
- 하네스를 사용하지 않은 팀원의 PR도 CI에서 `python3 "$BLUE_RUNNER" workflow design-audit --project <코드 프로젝트> --base <PR 분기 기준 SHA> --check`로 점검할 수 있다. 코드와 기획 저장소가 분리되어 있으면 CI에서도 같은 상대 위치에 체크아웃한다. 등록된 코드 변경에 시안 검토가 없으면 종료 코드 1을 반환한다. ui_paths는 UI 파일을 두는 범위다. 이 범위에 새 화면을 추가하면 대응하는 화면 매핑이 없어도 PR 점검에 표시된다. 시안 파일까지 함께 수정한 경우에도 검토 의견이 필요하다.
- `workflow design-ack <화면 ID> <코드 커밋> --project <코드 프로젝트> --evidence <점검 해시> --decision confirmed --note '같은 상태에서 버튼 위치와 복구 흐름 대조'`는 확인 기록을 남긴다. 보류는 `deferred`와 사유를 사용한다. 다른 팀원과 CI가 이 판단을 재사용하려면 반환된 `reviewed` 객체를 해당 매핑에 넣어 PR로 공유한다. 코드 커밋, 매핑 경로 또는 시안 근거가 달라지면 다시 확인한다. 로컬 DB와 개인 Pen 파일은 각 개발자의 컴퓨터에 보관한다.

**팀원이 코드만 고친 화면에서 작업할 때**는 현재 제품 코드를 기준으로 한다. 예를 들어 동료가 결제 화면에 쿠폰 버튼을 추가했고 공유 시안이 예전 그대로여도, 다음 작업의 기준 화면에는 쿠폰 버튼이 있어야 한다. `workflow ui-source --project web --screen checkout`로 미리 확인할 수 있다.

하네스는 자동으로 원격 기본 브랜치의 최신 커밋을 조회하고, 내 작업 브랜치가 갈라진 뒤 변경된 대상 화면 파일을 비교한다. 해당 변경이 내 체크아웃에 빠졌으면 파일명과 기준 커밋을 보여주고 작업을 기다린다. 필요한 Git 객체만 가져오며 작업 브랜치나 작업 파일을 수정하지 않는다. 팀이 `develop`에 작업을 모으면 프로젝트의 `ui_review.source_branch`에 `develop`을 지정한다. 여러 원격 중 하나를 지정할 때는 `source_remote`를 사용한다. 영향 경로를 특정하지 못하면 프로젝트 범위에서 확인한다.

팀 코드가 반영되어 있고 매핑된 시안의 일치 여부가 미확인이면, 해당 화면의 실제 소스 기반 전후 비교와 기존 동작의 회귀 검증을 사용한다. 독립 UX 이슈에서 가져온 승인판도 기준 소스가 바뀌면 다시 검토한다. 원격 연결이 없는 프로젝트에서는 로컬 소스가 기준이다. 동료가 아직 공유하지 않은 로컬 변경은 볼 수 없다.

동료의 코드를 가져온 개발자는 그 동료의 공유 시안을 대신 수정할 필요가 없다. 원래 변경 PR에서 영향받는 화면과 검토·보류 사유를 기록하고, 시안 담당자가 후속 제안을 검토할 수 있다. 다음 개발자는 최신 구현을 기준으로 자기 변경을 진행하며 팀 원본 반영 질문은 건너뛸 수 있다.

### 동료가 추가한 요소가 공유 시안에 빠진 경우

| 시점 | 제품 코드와 GitHub | 하네스의 팀 시안 후속 작업 |
|---|---|---|
| 동료가 #10 결제 버튼 추가 PR을 병합 | 팀 브랜치에 버튼이 들어간다. 이슈 종료는 저장소의 기존 PR 절차를 따른다. | 공유 시안에 버튼이 있는지 별도로 확인한다. |
| 내가 #20 버튼 색을 파란색으로 변경 | 버튼이 있는 현재 소스에서 구현하고 실제 전후를 검증한다. | 버튼이 없으면 ‘#20 파란색 반영 · 결제 버튼 추가 대기’를 로컬 DB에 저장한다. #20 구현은 계속한다. |
| 내 코드 PR이 병합되고 #20이 종료 | 제품에는 파란 버튼이 있다. | 후속 작업은 열린 상태다. 다음 작업 시작 때 터미널에 표시하고 대시보드 **화면 시안**에서도 볼 수 있다. |
| 동료가 팀 시안에 기존 버튼을 추가 | 새로운 코드 작업은 필요하지 않다. | 다음 점검에서 등록된 요소를 찾으면 **내 변경 반영 가능**으로 바뀐다. 기기별 이미지처럼 요소를 자동 판별할 수 없으면 **대상 확인 필요**로 표시한다. |
| 내가 파란색 변경 제안을 검토하고 팀 시안에 반영 | 팀이 정한 Git·PR 절차를 따른다. | 원격 원본이 검토한 제안의 최종 파일과 정확히 일치하면 다음 점검에서 완료 처리한다. 로컬 원본은 사용자 확인을 기록한다. |

`workflow design-followups`는 완료된 코드 이슈를 포함한 미반영 변경을 다시 확인하고, `--all`은 반영 확인 기록까지 보여준다. `design-link`로 일일 동기화를 켠 워크스페이스에서는 예약된 리더도 점검한다. 예약이 없으면 다음 하네스 작업 시작이나 명시적 점검에서 갱신한다. 점검은 GitHub 이슈·PR을 만들거나 닫는 권한, 원본을 편집하는 권한과 독립적이다. 개인 후속 기록은 해당 워크스페이스의 로컬 DB에 남는다.

요소 식별자가 나중에 정해졌으면 `design-locate <실행 ID> --revision <판> --target <팀 파일> --anchor <실제 요소 ID>`로 연결한다. 준비가 끝난 뒤 팀 파일의 최신 버전을 작업 폴더에 가져오고 `design-stage`로 이번 변경만 준비한다. 선행 변경까지 명시적으로 맡을 경우에만 `--include-prerequisite '버튼 추가와 색 변경을 함께 담당'`을 지정한다. 이 범위도 사람이 검토하는 변경안에 표시된다. 자동 판별이 어려운 형식은 실제 파일에서 요소를 확인하고 `--confirm-baseline '확인한 요소와 위치'`로 근거를 남긴다. 로컬 원본의 반영 확인 명령은 `design-finish <실행 ID> --revision <판> --target <팀 파일> --sha256 <최종 파일 SHA-256> --note '검토한 변경 확인'`이다.
