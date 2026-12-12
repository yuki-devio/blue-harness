---
name: pr-review
description: 요청한 PR을 생성하고 기존 검증을 요약하거나, 사용자가 특정 GitHub PR의 리뷰를 명시적으로 요청하면 pr-reviewer에게 배정해 한국어 리뷰 댓글을 게시한다.
---

### 세션에서 요청을 받은 경우

아래 blue.py는 이 스킬 기준 ../../scripts/blue.py의 실제 절대 경로다. 대상 프로젝트에서 실행하거나 초기화한 워크스페이스에서 --project를 지정한다. PR 링크를 자료로 받거나 이슈 구현·push·PR 생성·상태 확인을 요청받으면 그 요청만 처리한다.

- **“PR 만들어 줘”** — 저장소의 PR 규칙과 템플릿, 대상 브랜치와 커밋을 확인한다. 같은 head 저장소·브랜치와 base를 가진 열린 PR을 먼저 찾고, 필요한 경우 본문 파일로 gh pr create를 실행한다. 생성하거나 확인한 URL로 `pr summarize <URL> --run-id <완료된 실행 ID>`를 호출한다. 실행 ID가 없으면 생략한다. 기존 검증 근거의 일치 여부를 요약하고 PR·요약 링크를 반환한다.
- **“이 PR 리뷰해 줘”** — 하나의 PR을 URL이나 저장소와 번호로 특정한다. 현재 브랜치를 명시했다면 연결된 열린 PR을 확인한다. 대상이 모호하면 어느 PR인지 묻는다. `pr review <URL> --host <현재 CLI>`로 독립 검토 후 GitHub에 게시하고 반환된 리뷰 링크를 전달한다. 이번 실행기는 --runtime codex 또는 --runtime claude로 선택한다. 미리보기나 게시하지 말라는 요청에는 --preview를 사용한다.
- **Orca 세션** — 코디네이터가 명시적 PR 리뷰 요청에만 pr-reviewer Task 하나를 만든다. PR 제목·본문·diff·base·head와 프로젝트 규칙을 전달한다. 결과 객체와 검토한 URL·커밋을 url, base, head, result 키의 JSON 파일에 담고 `pr review <URL> --result-file <파일>`로 게시한다. 워커는 결과만 반환한다.

### pr-reviewer가 반환할 결과

판정, 근거와 미검증 범위를 한국어로 작성한다. 다음은 수정이 필요한 경우의 예다.

```json
{
  "status": "rework",
  "summary": "빈 장바구니에서도 결제 요청이 전송됩니다.",
  "checked": "결제 버튼에서 주문 생성 함수까지의 호출 경로를 코드로 확인했습니다.",
  "limitations": "실제 결제망 연동은 실행하지 않았습니다.",
  "findings": [{
    "severity": 3, "title": "상품이 없어도 결제를 시작할 수 있습니다.",
    "impact": "마지막 상품을 지우고 결제를 누르면 금액이 0원인 주문을 전송합니다.",
    "evidence": "버튼이 항상 활성 상태이고 주문 생성 함수에도 빈 목록 검사가 없습니다.",
    "action": "빈 목록에서는 주문을 중단하고 마지막 상품 삭제 후 요청이 발생하지 않는지 검사하세요.",
    "path": "src/cart.ts", "line": 42, "side": "RIGHT"
  }]
}
```

status는 확인된 결함이 있으면 rework, 필수 자료가 부족해 판정할 수 없으면 blocked, 확인한 범위에서 결함이 없으면 ok다. ok는 빈 findings를 사용한다. checked에는 실제로 읽은 경로나 실행한 검사를, limitations에는 미검증 항목을 기록한다. 지적마다 실제 파일 경로를 사용한다. 인라인 위치는 diff에 보이는 파일 줄 번호로 추가·유지된 줄은 RIGHT, 삭제된 줄은 LEFT다. 줄을 특정하기 어려운 지적은 line과 side를 모두 생략해 본문에 남긴다. 프로젝트가 요구하는 추가 항목은 report 객체에 넣는다. 게시자는 최신 base/head를 확인하고 GitHub COMMENT 리뷰 한 건에 판정과 인라인 댓글을 담는다.
