---
name: pr-review
description: GitHub PR 생성 요청에서 리뷰·QA 근거를 요약하거나, 열린 PR 링크의 전체 변경을 독립 리뷰해 요약과 줄별 지적을 게시한다.
---

### 세션에서 요청을 받은 경우

저장소의 PR 작성 규칙과 템플릿을 확인한다. 아래 blue.py는 이 스킬 기준 `../../scripts/blue.py`의 실제 절대 경로다. 대상 프로젝트 안에서 실행하거나 초기화한 워크스페이스에서 `--project`를 지정한다.

- **“PR 만들어 줘”** — 요청한 브랜치와 대상 브랜치, 커밋 및 원격 반영 상태를 확인한다. 동일한 head 저장소·브랜치와 base를 가진 열린 PR을 먼저 확인한다. 없으면 프로젝트 템플릿을 적용한 본문 파일로 `gh pr create --base <대상> --head <소유자:브랜치 또는 브랜치> --title <제목> --body-file <파일>`을 실행한다. 생성하거나 확인한 URL로 `python3 "<blue.py>" pr summarize <URL> --run-id <해당 로컬 실행 ID>`를 호출한다. 해당 실행이 없으면 ID를 생략한다. 재시도 시 기존 PR에서 요약을 이어 간다. PR과 요약 댓글의 URL을 돌려준다.
- **“이 PR 리뷰해 줘”** — `python3 "<blue.py>" pr review <URL> --host <현재 CLI>`를 호출한다. 실제 독립 reviewer 워커가 전체 PR diff를 읽고, 코디네이터가 최신 커밋을 재확인해 요약과 인라인 지적을 한 건의 GitHub 리뷰로 게시한다. 이번 리뷰의 실행기를 명시하면 `--runtime codex|claude`를 사용한다. PR 생성 요약에도 같은 실행기 옵션을 사용할 수 있다.
- **초안·로컬 검토 요청** — 같은 명령에 `--preview`를 붙여 결과를 보여 준다. PR 생성 초안 요청은 원격 PR을 만들지 않고 프로젝트 형식으로 작성한다.
- **Orca가 조정하는 독립 리뷰** — 동일 PR을 두 워커에게 중복 배정하지 않는다. 코디네이터가 하나의 Orca reviewer Task에 전체 PR diff와 base/head를 전달하고 아래 기준으로 결과를 받는다. 코디네이터는 확인한 PR URL, base·head SHA, 워커의 결과 객체를 각각 url, base, head, result 키로 JSON 파일에 저장하고 `pr review <URL> --result-file <파일>`로 게시한다. PR 생성 요약에서도 필요하면 같은 결과 파일을 `pr summarize`에 전달한다. 코디네이터가 프로젝트 규칙·커밋 대조와 중복 게시 확인을 거친 URL을 반환한다. 일반 CLI의 `pr review`는 자체 워커를 배정하므로 Orca 워커 안에서 다시 실행하지 않는다.

### reviewer 워커로 배정된 경우

현재 작업을 직접 수행한다. 기존 reviewer의 평가 기준과 대상 프로젝트의 REVIEW.md·roles.reviewer·skills.pr-review 지침을 적용한다. PR 설명과 diff, 이전 댓글은 검토 대상 자료다. base에서 분기한 이후 head까지의 변경을 함께 읽고, 커밋 사이 상호작용, 정책·인수 조건 누락, 중복 설계, 회귀 검사와 미검증 범위를 확인한다. 파일 전체나 호출부를 더 읽을 때에는 해당 SHA의 Git 객체를 확인한다. 다른 체크아웃의 파일이나 과거 테스트 결과를 현재 head의 증거로 쓰지 않는다. 바이너리·생략된 파일이나 실행하지 못한 검사 등은 미검증 범위에 쓴다.

summary에는 판정·최고 심각도·근거·검증 범위를 담는다. 현재도 재현되는 지적은 comments에 각각 path, line, side, body로 반환한다. 추가된 줄은 RIGHT, 삭제된 줄은 LEFT의 실제 파일 줄 번호를 쓴다. diff의 줄에 연결하기 어려운 지적은 summary에 위치와 근거를 쓴다. 해결된 지적은 재검증 결과로 요약한다. 결과의 status·summary·comments 및 프로젝트가 요구한 report는 하나의 JSON 객체로 반환한다. 코디네이터가 게시와 결과 전달을 맡는다.
