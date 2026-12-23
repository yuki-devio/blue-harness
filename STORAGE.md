# Blue Harness 로컬 저장 구조

미등록 프로젝트와 legacy 모드에서는 워크스페이스마다 `.blue-harness/runtime/`에 실행 기록을 보관한다. 플러그인 업데이트와 작업 기록의 수명은 독립적이다. 작업 기록을 백업하거나 다른 컴퓨터로 옮길 때는 실행이 끝난 뒤 이 디렉터리를 함께 복사한다. SQLite만 복사하면 연결된 보고서와 시안 파일이 빠진다.

| 자료 | 원본 위치 | 선택 이유와 조회 방법 |
|---|---|---|
| 실행 ID·상태·현재 단계·재시도·승인과 답변·워커 배정·도구 활동 | `runtime/workflows.sqlite3` | 실행을 재개하고 시간순으로 검색한다. 대시보드의 현재 작업과 에이전트 로그에서 확인한다. |
| 개인 구현 계획·스텝과 검증 방법·인계·담당 역할·의존성 | 같은 DB의 실행 상태 | 오케스트레이터와 후속 워커가 사용한다. 개발자용 작업일지에도 계획을 표시한다. |
| 담당 이슈와 상하위 이슈 관계·게시 영수증·역할별 피드백·교훈 채택·발생 이력·예방 검사 결과·정기점검 결과·프롬프트 크기 | 같은 DB의 관계·조회 테이블 | 이슈 번호 검색, 중복 게시 방지, 후속 에이전트의 지침 조회에 사용한다. |
| 버그 재현·회귀 전후 비교·QA 증거·코드 리뷰·사용자 정의 단계 보고서·실행별 에이전트 회고 | `runtime/reports/<SHA-256>.html` | 독립 실행형 HTML에 사람이 읽는 내용과 기계 판독용 데이터를 함께 보관한다. DB에는 실행·단계·판정·요약과 파일 식별자를 둔다. 대시보드 **작업 보고서** 또는 작업 상세에서 열 수 있다. |
| 시안·화면 상태·소스 기반 캡처 | `runtime/ui-reviews/` | 각 판의 비교 HTML과 자산을 보관한다. DB는 실행·이슈·판·승인 상태·경로를 연결한다. 독립 검증 보고서도 작업 보고서 HTML로 보관한다. |
| 작업 폴더·시안 판·임시 작업 자료 | `runtime/tasks/<실행 ID>/` | README.md에서 담당 이슈, 작업일지, 보고서와 승인 상태를 확인한다. ui/는 기존 판별 자료에 연결되고 artifacts/는 이번 작업의 캡처·로그를 보관한다. by-issue에서 저장소와 이슈 번호로 찾을 수 있다. |
| 개인용 서비스 전체 시안·원본 연결·버전 | `runtime/design-master/` | service.pen과 atlas.js·assets/는 화면을 표시하고 index.json은 화면 ID, 변경자, 버전별 자산과 출처를 보존한다. |
| 작업일지 | `runtime/journals/*.md` | 실행 순서, 결정, 변경과 보고서 링크를 한 문서로 읽는다. 실행 기록에서 다시 생성할 수 있다. |
| 워크스페이스 인덱스·프로젝트 규칙·역할 라벨·스타일 가이드 | `.blue-harness/`의 JSON 및 프로젝트별 가이드 Markdown | 초기화 결과와 개발자가 편집하는 설정이다. 레거시 개인 규칙은 `runtime/personal-rules.json`에 두며 등록 프로필에서는 실행 범위 내 `personal-rules-<project-key>.json`으로 대상 프로젝트별로 분리한다. |
| 병렬 작업 사본·워커 결과·임시 로그 | `runtime/parallel/` | 실행 중 분리된 변경을 준비하고 합류·충돌을 확인하는 데 사용한다. 최종 판정은 리뷰와 QA에 기록한다. |
| 팀 정책·PRD·확정된 조직 공용 시안 | init으로 확인한 소유 프로젝트 원본 | 팀원이 사용하는 정책·명세는 해당 저장소의 기여 절차를 따른다. 로컬 보고서를 생성해도 원격에 게시되지 않는다. |

기존 SQLite 형식도 읽을 수 있다. 종료된 과거 실행은 해당 워크스페이스에서 `python3 <플러그인>/scripts/blue.py workflow archive-reports`로 HTML과 연결할 수 있다. 이 작업은 기존에 저장한 내용을 옮긴다. 과거에 수집하지 않은 수정 전 결과를 생성하지 않는다.

## 이전 작업 자료 정리

새 캡처·점검 스크립트·로그는 실행별 `runtime/tasks/<실행 ID>/artifacts/`에서 확인한다. 새 워크스페이스의 내부 실행 잠금은 `runtime/locks/`에 둔다. 구버전 해시 잠금이 있는 곳에서는 그 이름을 계속 사용해 실행 중인 구버전과 같은 잠금을 잡는다.

프로젝트 루트에서 설치된 실행기의 `workflow organize-runtime`을 사용한다.

| 명령 인수 | 동작 |
|---|---|
| 옵션 없음 | 변경 없이 대상과 과거 실행 색인 누락을 표시 |
| `--apply` | 예전 `issue-6-*` 같은 자료에 `runtime/tasks/by-issue/issue-6/artifacts/`에서 열 수 있는 링크를 만들고 로컬·Orca 작업 색인을 보충 |
| `--offline` | 기존 경로를 실제로 옮길 경우의 계획과 보류 사유를 표시 |
| `--offline --apply` | 구버전 CLI와 외부 도구를 종료한 뒤 적용한다. 미참조 자료와 유휴 잠금의 실제 위치를 옮겨 최상위 목록을 정리 |

이슈 번호만 있는 과거 파일은 저장소나 실행 ID를 추측하지 않는다. 같은 번호를 쓰는 저장소가 여럿이면 과거 파일의 소유자를 직접 확인한다. 오프라인 이동 전에는 외부 북마크·에디터 탭·스크립트가 기존 경로를 사용하는지도 확인한다. 하네스는 자체 DB·보고서 등에 참조된 자료, 진행 중인 이슈, 상대 경로를 사용하는 스크립트·링크 포함 폴더 등을 기존 위치에 보존하고 연결한다. 다른 파일이 이미 있는 대상은 덮어쓰지 않는다. SQLite·작업일지·HTML 보고서·기존 시안 원본은 각 표준 위치를 유지한다.

## 수정 전후 비교

버그 수정은 재현 → 구현 → 리뷰 → 같은 조건의 QA 순으로 진행한다. 비교만 요청하면 `workflow start regression-test --task "이전 릴리스와 현재 버전에서 빈 입력 비교"`를 쓴다. 일반 구현도 `--regression`으로 비교를 지정할 수 있다. 구현 전 점검자가 기존 동작에 미칠 영향을 확인해 기준 검사를 추가할 수도 있다.

비교 보고서에는 사례·입력·환경·기대값, 실제 명령과 관찰값, 시각·버전·도구 결과·출력 지문을 기록한다. 로컬 CLI는 Codex 또는 Claude Code가 실행한 명령의 이번 출력에서 관찰값을 확인한다. 버그 수정에서 실패를 재현하지 못하거나 같은 조건의 재검사 근거가 없으면 대기한다. 실제값이 여전히 다르면 QA가 재작업을 요청한다. 운영 비밀이나 개인 식별자가 포함된 값은 검사 자체에서 비식별화한다. 전체 stdout은 비교 보고서에 복제하지 않는다.

팀 시안 검토에서 원본·제안 사본과 읽기 전용 비교 HTML은 `.blue-harness/runtime/design-proposals/<해시>/`에 둔다. SQLite에는 실행·판별 검토 상태, 의견, 시안 점검 기록과 이슈 연결을 저장한다. 사전 승인 표현 변경의 전후 비교서도 같은 화면 시안 보관소에서 이슈 번호로 조회한다. 팀이 재사용할 확인 기록은 프로젝트 설정의 화면 매핑에 명시적으로 넣어 PR로 전달한다.

`design_followups`는 실행·승인판·팀 시안 파일별로 선행 요소, 내 변경, 이슈, 최근 점검과 최종 반영 근거를 보관한다. 제품 이슈의 종료나 예약 점검은 후속 기록을 삭제하지 않는다.

## 사용자 홈과 등록 프로젝트

공통 배포 엔진은 설치된 플러그인 폴더의 `scripts/`, `ontology/`, `agents/`, `skills/`, `workflows/`, `hooks/`에 있다. 배포 엔진의 공통 어휘와 SHACL 규칙은 `ontology/core.ttl`, `ontology/shapes.ttl`에 있다.

```text
~/.blue-harness/                      사용자 홈 (BLUE_HARNESS_HOME으로 변경)
  README.md
  personal/                           개인 공통 자료
    settings/                         개인 설정 보관
    knowledge/                        승인된 개인 RDF 지식
    ontology/                         승인된 개인 어휘·제약
    candidates/                       개인 후보 보관 영역
  profiles/
    personal/                         개인 프로젝트용 독립 프로필
    example-company/                  회사 프로필 예시
      profile.json
      knowledge/                      승인된 회사 지식
      ontology/                       승인된 회사 어휘·제약
      candidates/                     회사 후보 보관 영역
      projects/
        example-shop/                 서비스 등록
          project.json                복수 repo_id·spec_id와 원본 경로
          knowledge/                  서비스 승인 지식
          ontology/                   서비스 승인 어휘·제약
          candidates/                 서비스 후보 보관 영역
          graphs/
            index.sqlite3             판·현재 포인터·승인·실행 검색 결과 색인
            expected/<sha256>.ttl     승인된 Spec 기반 그래프
            observed/<sha256>.ttl     통합 Git commit 기반 그래프
            candidate/<sha256>.ttl    미승인 그래프·지식·온톨로지·PR 후보
            evidence/<sha256>.json    원본 경로·위치·해시·commit·추출 방법
      runtime/
        example-shop/
          <workspace-key>/            고정 워크스페이스별 실행 폴더
            workflows.sqlite3
            journals/
            reports/
            locks/
            tasks/
            parallel/
            ui-reviews/
            design-master/
            worktrees/
      cache/
        example-shop/<result_id>.json  검색·검증 입력과 실제 판 및 결과
```

등록 시 만들어지는 관리 폴더에는 README를 넣는다. 폴더별 용도와 사용 예시는 [전체 폴더 구조](STRUCTURE.md)에 있다. 실행 중 세부 자료 폴더는 기존 실행기가 필요할 때 생성한다. 개념 후보는 서비스의 `graphs/candidate`에 판으로 저장하며 승인된 개인·회사·서비스의 Turtle은 해당 계층에 반영된다. 계층별 후보 Turtle은 해당 `candidates/`에도 보관된다. 승인된 계층의 `approved.json`은 승인 대상 ID와 Turtle 지문을 기록하며 조회 시 이 목록의 파일만 합성한다. 개인 `settings/execution.json`은 등록 서비스에 프로젝트 실행기 설정이 없을 때 사용하는 기본값이다.

같은 project_id를 서로 다른 회사에 등록할 수 있으며 동일 Git common dir을 중복 등록할 수 없다. linked worktree는 Git common dir를 통해 탐지한다. 명시적인 `--workspace` 등록 시 서비스의 고정 실행 범위로 사용한다. 통합 ref는 저장소별로 기록된다. 등록 시 `--repo-ref api=refs/heads/release`처럼 개별 ref를 지정할 수 있다. 등록 시 지정한 ref의 실제 Git 객체가 있어야 한다. 프로필의 추가 및 등록은 기존 사용자 파일과 외부 Git·Spec 위치를 보존한다. `--spec ID=디렉터리`는 등록 경계의 MD·Markdown·HTML·HTM 파일을 재귀 발견하며 심볼릭 링크와 .git 내부를 건너뛴다. 파일별 경로와 해시를 승인판과 비교해 추가·삭제·변경을 기록한다.

기존 프로젝트의 `.blue-harness.json`, `.blue-harness/rules.json`, ownership.json, workspace.json은 팀이 관리하는 원본이다. 등록된 서비스의 개인 지침과 새 실행 DB는 사용자 홈의 해당 실행 범위에 저장된다. 과거 기록은 원래 위치에서 `--profile legacy`로 조회한다. 수동 이동이 필요할 때는 실행 종료 후 DB와 연결 자료를 함께 보관한다.

등록 서비스의 고정 실행 범위에서 정책 소유 프로젝트·원본·관련 문서와 이슈 대상 프로젝트를 확인한다. 단일 역할, 로컬 워크플로우의 시작·재개, Orca 인계, 이슈 조회·관계 기록·게시에서 다른 등록 프로필이나 서비스에 속한 대상을 거부한다. GitHub 이슈 저장소의 등록 소유자가 여럿인 경우에도 거부하며 Git origin과 이슈 양식에 지정된 저장소를 함께 확인한다.

검증 결과는 `evaluated_code_commits`에 사용한 저장소별 커밋을 기록한다. PR 후보의 head와 나머지 저장소의 observed 커밋으로 승인된 구현·테스트 근거의 파일 지문과 인용 위치를 다시 확인한다. 유효하지 않은 근거는 `revalidation_candidates`에 남기고 해당 구현·테스트 관계를 현재 검증 그래프에서 제외한다. `shacl_conforms`는 SHACL 엔진의 결과이며 `conforms`에는 원문 근거 검증 결과도 반영한다.

그래프 판의 색인과 포인터는 SQLite 트랜잭션을 사용한다. 파일 경로 및 지문은 증거이며 그래프 후보의 의미 판단은 검토 대상이다. 자동 추출 범위는 MD 제목, HTML id, Python 클래스·함수 및 Git blob의 파일 단위 근거다. 이름이 같아도 구현·테스트 관계를 자동으로 확정하지 않는다. RDF 쿼리는 로컬 읽기 전용이며 원격 SERVICE, FROM, OWL imports 및 실행형 SHACL은 지원하지 않는다.
