# 예시 회사의 결제 서비스 지식 관리

이 예시는 가상의 경로와 서비스를 사용한다. 별도의 임시 홈을 설정해 기존 사용자 자료와 분리할 수 있다. `BLUE_RUNNER`는 설치된 플러그인의 scripts/blue.py 절대 경로다.

## 등록과 엔진 설치

```sh
export BLUE_HARNESS_HOME="$(python3 -c 'import pathlib,tempfile; print(pathlib.Path(tempfile.mkdtemp()).resolve())')/knowledge"
demo="$(python3 -c 'import pathlib,tempfile; print(pathlib.Path(tempfile.mkdtemp()).resolve())')"
mkdir "$demo/api" "$demo/web" "$demo/specs"
mkdir "$demo/specs/policy"
for repo in api web; do
  git -C "$demo/$repo" init -b main
  git -C "$demo/$repo" config user.name Example
  git -C "$demo/$repo" config user.email example@example.invalid
  printf 'def checkout():\n    return True\n' > "$demo/$repo/checkout.py"
  git -C "$demo/$repo" add .
  git -C "$demo/$repo" commit -m example
done
printf '# Checkout\n## Empty cart\n' > "$demo/specs/spec.md"
printf '<h1 id="refund">Refund policy</h1>\n' > "$demo/specs/policy/refund.html"
printf '# 회원탈퇴\n예약과 리뷰 및 포인트 데이터를 처리한다.\n' > "$demo/specs/membership.md"
python3 "$BLUE_RUNNER" profile init
python3 "$BLUE_RUNNER" profile create example-company
python3 "$BLUE_RUNNER" project register example-company shop \
  --repo api="$demo/api" --repo web="$demo/web" \
  --spec requirements="$demo/specs"
python3 "$BLUE_RUNNER" project detect "$demo/api"
python3 -m pip install -r "$(dirname "$BLUE_RUNNER")/../ontology/requirements.txt"
```

Python 3.9 이상의 가상 환경에서 선택적 엔진을 설치하고 그 Python으로 그래프 명령을 실행한다. 기존 CLI는 Python 3.8에서 선택적 엔진 없이 사용할 수 있다.

## Spec 후보와 통합 관찰

같은 프로필·서비스를 명령으로 지정하는 편의 함수를 정의한다.

```sh
graph() {
  python3 "$BLUE_RUNNER" graph --profile example-company --project-id shop "$@"
}
graph discover
graph scan
graph status
```

scan 결과의 revision을 기록한다. 원본 Spec 및 후보 graph의 source_id, locator, sha256을 확인한 다음 정확한 판을 승인한다.

```sh
graph approve <scan-revision>
graph observe api "$(git -C "$demo/api" rev-parse HEAD)"
graph observe web "$(git -C "$demo/web" rev-parse HEAD)"
graph search 'Checkout Empty cart'
graph query 'SELECT ?node ?label WHERE { ?node <http://www.w3.org/2000/01/rdf-schema#label> ?label }'
graph validate
```

observe는 등록된 통합 ref의 조상인 실제 commit만 받아들인다. PR의 head가 아직 통합 ref에 포함되지 않으면 후보 검증만 가능하다. squash/rebase인 경우 실제 통합 결과 commit을 사용한다. Spec 후보 승인 이후 다른 Spec의 판은 다시 scan하고 승인한다.

## 의미 관계 후보

자동 추출된 제목과 심벌은 원문 확인 자료다. 검토자가 실제 관계 및 근거를 확인해 Turtle 후보를 작성한다. 아래 예시는 구현·테스트 관계가 아직 확인되지 않은 기능을 의도적으로 넣어 SHACL 위반을 재현한다.

```sh
cat > "$demo/feature.ttl" <<'TURTLE'
@prefix bh: <urn:blue-harness:> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
bh:checkout a bh:Feature ; rdfs:label "Checkout" .
TURTLE
graph propose "$demo/feature.ttl" --target knowledge --layer project
graph validate --candidate <candidate-revision>
graph approve <candidate-revision>
graph search Checkout
graph result <result_id>
graph evidence <scan-revision>
```

기능의 실제 구현 및 테스트를 찾으면 각각 `bh:Implementation`, `bh:Test` 유형을 선언하고 `bh:implements`, `bh:tests`, `bh:hasEvidence`로 연결한다. evidence URI는 추출 그래프에서 `bh:hasEvidence` 관계로 찾을 수 있다. 구현 및 테스트 원문은 평가 중인 Git 커밋에서 검증 가능해야 한다. 검증할 수 있는 코드 근거 또는 필요한 유형이 누락된 관계는 `coverage_candidates`에 표시된다. 개인 지식은 `--layer personal`, 회사 지식은 `--layer profile`을 선택한다. 어휘·제약 변경은 `--target ontology` 후보로 검토한다. 기존 승인된 계층 판을 수정하려면 `propose --replace <기존 승인 ID>`로 새 판을 제안한다. 승인 시 이전 판 파일을 보존하고 현재 승인 목록만 갱신한다. 승인된 Spec 의미 관계는 `--target expected`로 제안하고 현재 Spec 지문과 대조한 후 승인한다.

## 회원탈퇴 관련 영향 발견 및 원문 근거 후보

위 회원탈퇴 Spec의 두 번째 행을 읽고 분석 워커가 제안할 수 있는 결과 예시다. 연결 대상은 예약, 리뷰, 포인트이며 리뷰 관계의 방향이 반대로 되어 있다. 아래 Python은 실제 원문 해시와 경로를 담아 동일한 결과 형식의 JSON을 만든다.

```sh
python3 - "$demo" <<'PY_EXAMPLE'
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
spec = root / "specs/membership.md"
turtle = """
@prefix bh: <urn:blue-harness:> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
bh:withdrawal a bh:Feature ; rdfs:label "회원탈퇴" ; bh:affects bh:booking .
bh:booking a bh:Feature ; rdfs:label "예약" ; bh:requires bh:points .
bh:review a bh:Policy ; rdfs:label "리뷰" ; bh:dependsOn bh:withdrawal .
bh:points a bh:Data ; rdfs:label "포인트" .
"""
evidence = [
    dict(node="urn:blue-harness:" + node, source_id="requirements", path=str(spec),
         locator="L2", sha256=hashlib.sha256(spec.read_bytes()).hexdigest(),
         revision="working-copy", label="예약과 리뷰 및 포인트 데이터를 처리한다.")
    for node in ("withdrawal", "booking", "review", "points")
]
(root / "analysis.json").write_text(
    json.dumps(dict(turtle=turtle, evidence=evidence), ensure_ascii=False),
    encoding="utf-8")
PY_EXAMPLE
revision=$(graph discover --candidate-file "$demo/analysis.json" |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["revision"])')
graph evidence "$revision"
graph validate --candidate "$revision"
# 이 예시 후보의 원문과 검증 결과를 확인한 후 다음 승인 명령을 실행한다.
graph approve "$revision"
graph search '회원탈퇴 처리'
```

출력의 matches에서 회원탈퇴와 함께 예약, 리뷰, 포인트를 확인할 수 있다. 각 path는 실제 관계와 방향을 담고 evidence_nodes와 evidence는 해당 원문 위치 및 지문을 연결한다. 예약의 구현과 테스트 관계가 없으므로 missing_candidates에 조사 대상이 나온다. 이 예시의 SHACL 검증은 구현·테스트 미연결을 표시한다. Spec이 수정되거나 하위 문서가 추가·삭제되면 이후 검색의 spec_changes에 나타난다.

로컬 workflow의 preflight·impact 등 분석 단계 및 Orca brief는 동일한 discovery를 제공한다. 워커는 graph_candidate 객체를 결과에 포함시키고 조정자는 graph_analysis에 후보 revision 또는 근거 검증 거절 사유를 기록한다. 일반 검색 결과에 후보 관계가 나타나는 시점은 명시적 승인 이후다.

## 개발과 PR

```sh
cd "$demo/api"
python3 "$BLUE_RUNNER" workflow brief implementation --step preflight \
  --task 'Checkout empty cart' --run-id example-run
python3 "$BLUE_RUNNER" run backend --task 'Checkout empty cart'
python3 "$BLUE_RUNNER" workflow start implementation --task 'Checkout empty cart'
```

역할 및 워크플로우 명령은 실제 CLI 실행기 설치와 로그인이 필요하다. Orca에서는 실제 Run ID를 brief와 announce에 전달한다. 등록된 저장소의 실제 GitHub PR 검토는 `python3 "$BLUE_RUNNER" pr review <PR-URL> --preview`로 수행한다. PR base/head 객체를 로컬에서 확인할 수 있어야 하며 검증 결과 ID는 stderr에 표시된다. 로컬 예시 저장소에는 GitHub PR이 없으므로 이 명령은 실제 PR을 가진 프로젝트에서 사용한다. 후보 검증은 통합 observed 포인터를 바꾸지 않는다.

## 지원 범위

자동 추출은 파일·MD heading·HTML id·Python 함수와 클래스 범위다. Spec 내용의 의미 관계와 코드 동작·테스트 충족 여부는 원문 및 실제 검사를 통해 확인한다. 임의의 온톨로지 충돌 해결이나 모든 언어의 심벌 분석은 지원하지 않는다. SHACL 적합 판정은 등록된 제약에 대한 결과다.
