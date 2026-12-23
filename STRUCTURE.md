# Blue Harness 전체 폴더 구조와 사용자 예시

설치된 공통 엔진은 개발 업무를 실행하고 RDF/OWL/SHACL 규칙을 제공한다. 사용자 홈은 개발자의 개인 지식과 회사별 프로젝트 자료를 관리한다. 등록된 서비스의 코드와 Spec은 기존 팀 소유 경로에서 참조한다.

## 1. 공통 배포 엔진 및 개발 저장소

```text
blue-harness/
├── .agents/plugins/marketplace.json       Codex 설치 마켓플레이스
├── .claude-plugin/marketplace.json        Claude Code 설치 마켓플레이스
├── plugins/
│   └── blue-harness/
│       ├── .claude-plugin/plugin.json     Claude 플러그인 등록 정보
│       ├── .codex-plugin/plugin.json      Codex 플러그인 등록 정보
│       ├── AGENTS.md                      공통 실행 지침
│       ├── agents/                        역할 정의 (preflight.md, backend.md 등)
│       ├── skills/                        역할별 실행 절차 (<스킬>/SKILL.md)
│       ├── workflows/                     역할과 단계 순서 (implementation.json 등)
│       ├── scripts/                       CLI·실행기 (blue.py, profiles.py, graph_knowledge.py 등)
│       ├── hooks/                         훅 등록 (hooks.json)
│       ├── references/                    공통 참고 문서 (design-baseline.md)
│       ├── templates/                     시안·작업용 기본 자산 (service.pen 등)
│       └── ontology/                      공통 RDF 엔진 정의 및 domains/ 범용 도메인 규칙·검증 사례
│           ├── core.ttl                   OWL 개념 및 관계
│           ├── shapes.ttl                 SHACL 요구 조건
│           ├── requirements.txt           선택 설치 의존성
│           └── EXAMPLE.md                 실제 사용 명령 예시
├── tests/                                 CLI 및 계약 회귀 테스트
├── dist/                                  이전 배포 ZIP 및 화면 예시
├── README.md                              설치·사용 안내
├── COMPONENTS.md                          전체 구성 요소 설명
├── STORAGE.md                             저장 계약 및 레거시 사용 방법
└── STRUCTURE.md                           이 폴더 구조 설명
```

플러그인의 각 주요 폴더에 README가 있다. agents/README는 자동 역할 로더가 Markdown 역할 파일만 읽는 기존 규칙을 보존하도록 확장자 없이 둔다. Python CLI는 설치 위치의 scripts/blue.py를 실행하고, 등록 서비스에 필요한 경우 선택적 RDF 엔진을 사용한다.

## 2. 사용자 홈 및 회사별 프로필

기본 경로는 `~/.blue-harness`다. `BLUE_HARNESS_HOME`으로 임시 홈을 지정할 수도 있다. 아래 예는 가상의 회사와 서비스다.

```text
~/.blue-harness/
├── README.md
├── .registry.lock                        등록 및 승인 목록 갱신 잠금
├── personal/                             개발자 개인 공통 자료
│   ├── settings/                        개인 실행기 기본값 (execution.json)
│   ├── knowledge/                       승인된 개인 RDF 지식
│   ├── ontology/                        승인된 개인 온톨로지
│   └── candidates/                      개인 지식·온톨로지 승인 후보
└── profiles/                             회사 또는 개인 프로젝트 단위
    ├── personal/                         개인 프로젝트용 독립 프로필
    │   └── ...                           아래 회사와 동일 구조
    ├── example-company/
    │   ├── profile.json                  프로필 식별자
    │   ├── knowledge/                    회사 공통 승인 지식
    │   ├── ontology/                     회사 공통 승인 어휘·SHACL 규칙
    │   ├── candidates/                   회사 공통 승인 후보
    │   ├── projects/
    │   │   └── example-shop/
    │   │       ├── project.json          저장소 ID·경로·통합 ref, Spec ID·경로
    │   │       ├── knowledge/            서비스별 승인 개념·관계
    │   │       ├── ontology/             서비스에 적용하는 어휘·규칙
    │   │       ├── candidates/           서비스 지식·온톨로지 후보
    │   │       └── graphs/
    │   │           ├── index.sqlite3     불변 판 ID·현재 판·승인·Run 조회 고정
    │   │           ├── expected/         승인한 Spec 기반 Turtle 판
    │   │           ├── observed/         통합 커밋별 실제 구조 Turtle 판
    │   │           ├── candidate/        미승인 추출·의미 관계·PR 후보
    │   │           └── evidence/         판별 JSON 원문 위치·지문·커밋
    │   ├── runtime/
    │   │   └── example-shop/
    │   │       └── <workspace-key>/      실행 위치별 고정 범위
    │   │           ├── workflows.sqlite3 실행 상태·검토·개발 교훈
    │   │           ├── personal-rules-<project-key>.json 대상 프로젝트별 개인 역할 지침
    │   │           ├── journals/         실행 일지
    │   │           ├── reports/          검토·검증 HTML 보고서
    │   │           ├── locks/            실행 잠금
    │   │           ├── tasks/            Run별 작업 자료와 artifacts/
    │   │           ├── parallel/         병렬 작업 사본 및 결과
    │   │           ├── worktrees/        격리된 Git 작업 트리
    │   │           ├── ui-reviews/       검토 대상 UI 판
    │   │           ├── visual-evidence/  화면 검증 근거
    │   │           ├── design-guides/    UI 지침 자료
    │   │           ├── design-master/    개인 시안 색인 및 자산
    │   │           └── design-proposals/ 팀 시안 반영 제안
    │   └── cache/
    │       └── example-shop/            검색·검증 결과
    │           ├── <result_id>.json      실제 질의·판·근거·검증 결과
    │           └── request-<hash>.json  동일 입력 캐시 참조
    └── other-company/                   별도의 회사 프로필 (동일 구조)
```

등록과 고정 실행 범위 생성 시 관리되는 각 폴더에는 README가 자동 생성된다. 실행 자료의 세부 폴더는 필요한 단계에서 생성한다. knowledge/ 및 ontology/의 승인판 목록은 approved.json에 관리되고 원본 Turtle 파일은 판 ID로 보관된다. 회사별 폴더에 같은 서비스 ID를 사용할 수 있으며 한 Git 저장소의 교차 등록은 거부된다.

## 3. 팀 프로젝트 원본 연결

```text
~/work/example-company/
├── api/           Git API 저장소 (기존 위치)
├── web/           Git 웹 저장소 (기존 위치)
└── specs/         팀 Spec 디렉터리 또는 별도 Git 저장소
    ├── membership.md
    └── policy/
        └── points.html
```

`BLUE_RUNNER`는 설치된 scripts/blue.py 절대 경로다. 기존 Git 저장소의 main ref가 존재하는 예시다.

```sh
python3 "$BLUE_RUNNER" profile init
python3 "$BLUE_RUNNER" profile create example-company
python3 "$BLUE_RUNNER" project register example-company example-shop \
  --repo api="$HOME/work/example-company/api" \
  --repo web="$HOME/work/example-company/web" \
  --spec requirements="$HOME/work/example-company/specs"
python3 "$BLUE_RUNNER" project detect "$HOME/work/example-company/api"
```

디렉터리 등록은 하위 MD·Markdown·HTML·HTM 파일을 재귀 발견하고 심볼릭 링크와 .git 내부를 제외한다. 단일 파일도 같은 --spec으로 등록한다. 등록 서비스에서 작업을 시작하면 Git common dir와 등록 경로를 통해 프로필을 찾는다. 기존 레거시 실행은 해당 워크스페이스에서 --profile legacy로 조회할 수 있다.

## 4. 회원탈퇴 영향 파악

예시 Spec에서 회원탈퇴는 예약 취소 및 포인트 처리 정책에 영향을 주고, 작성된 리뷰에도 후속 처리 규칙이 있다고 가정한다. 분석 워커가 실제 원문을 확인하여 아래 관계를 제안할 수 있다.

```mermaid
graph LR
  W[회원탈퇴] -->|affects| B[예약]
  R[리뷰] -->|dependsOn| W
  B -->|requires| P[포인트]
```

선택 RDF 환경을 설치한 후 프로젝트의 명령 범위를 지정한다.

```sh
graph() {
  python3 "$BLUE_RUNNER" graph --profile example-company --project-id example-shop "$@"
}
graph discover
graph status
graph search '회원탈퇴 처리'
```

discover는 Spec 파일 목록·해시·추출 후보, 저장소의 HEAD/통합 ref·변경 상태·코드 추출 후보를 반환한다. 프로젝트에 지식 그래프가 없어도 구현 전 점검과 영향 분석 단계에서 이 자료를 받는다. 각 단계의 분석 워커는 Spec과 코드를 직접 읽고 근거가 있는 RDF 후보를 결과의 graph_candidate에 담는다. 조정자가 원문 지문과 인용 행을 확인한 뒤 서비스 knowledge 후보로 보관한다. 사용자가 직접 작성한 동일 형식 JSON도 `graph discover --candidate-file /path/to/analysis.json`으로 등록할 수 있다.

```sh
graph evidence '<후보 revision>'
graph validate --candidate '<후보 revision>'
graph approve '<검토한 후보 revision>'
graph search '회원탈퇴 처리'
graph result '<검색 result_id>'
```

검색은 승인된 관계를 최대 3단계, 100노드까지 정방향·역방향으로 따라간다. 예를 들어 예약 및 리뷰는 한 단계, 포인트는 두 단계의 경로로 발견된다. 구현·테스트 및 원문 근거를 추가 확인할 노드는 missing_candidates에서 볼 수 있다. 구현·테스트 관계의 대상은 각각 Implementation, Test 유형과 평가 중인 Git 커밋에서 확인 가능한 코드 원문 근거가 필요하다. 근거 또는 유형이 누락된 관계는 coverage_candidates에, 변경·삭제된 근거는 revalidation_candidates에 표시되며 검증에 실패한다. 관계의 실제 의미와 누락 여부는 원문 및 테스트로 확인한다. Spec 파일이 추가·삭제·변경되면 spec_changes에 표시되며 기존 승인판은 그대로 조회할 수 있다.

상세 명령과 가상의 실행 가능한 예제는 [온톨로지 사용 예시](plugins/blue-harness/ontology/EXAMPLE.md), 기존 설치 및 작업일지 구조는 [STORAGE.md](STORAGE.md)에서 확인한다.

개발 착수·PR 리뷰·통합 브랜치 검토·지식 승인 요청과 실제 결과 저장 위치는 [지식 기반 개발 흐름](KNOWLEDGE-WORKFLOW.md)에 정리했다. 코어 도메인별 적용 조건과 검증 예시는 [공통 도메인 검증 목록](plugins/blue-harness/ontology/domains/DOMAIN-CHECKS.md)을 참고한다.
