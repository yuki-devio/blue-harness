---
name: issue-management
description: 프로젝트의 이슈 작성 규칙·제목·본문·라벨 양식을 저장하거나 변경한다. 해당 양식에 맞춰 이슈 초안을 만들고, 사용자가 생성을 요청하면 GitHub에 등록해 번호와 링크를 반환한다.
---

명령은 이 스킬 기준 `../../scripts/blue.py`로 실행한다. 단독으로 “이슈 만들어 줘”라고 하면 대상 프로젝트에서 `workflow start issue-create --project <상대경로> --task <요청>`을 실행한다. Orca 요청은 [orca-workflow](../orca-workflow/SKILL.md)에 연결한다. 기능·정책·버그 등 다른 작업과 함께 게시를 요청하면 해당 흐름에 `--publish-issue`를 지정한다. 별도 GitHub 저장소에서 추적할 때는 `--issue-project`로 이슈 양식을 소유한 프로젝트를 지정한다. 이슈 링크 조회·기존 이슈 수정·초안만 요청한 경우 새 이슈를 게시하지 않는다.

배정된 `issue-draft` 단계에서는 앞선 검토 결과, 원본, 기존 이슈와 비교해 새 작업 한 건의 범위와 인수 조건을 작성한다. 같은 작업을 추적하는 이슈가 확인되면 그 번호·URL과 중복 사유를 반환하고 새로 만들지 않도록 blocked로 알린다. 전달받은 `issue_format.instructions`를 문체·내용·작성 순서에 적용하고 완성한 초안과 대조한다. 지침 문장 자체는 본문에 붙이지 않는다. `issue_format`의 제목·본문·라벨에서 사용하는 모든 `{{필드명}}`의 값을 결과의 `fields` 객체에 문자열로 담는다. 요청에서 명시한 추가 라벨은 `fields.extra_labels` 배열에 담는다. 한 건의 초안 워커는 원격 게시를 수행하지 않는다.

사용자가 프로젝트 양식 저장을 요청하면 해당 프로젝트의 `.blue-harness/issues.json`에 repository, title, body 또는 body_template, labels, instructions 중 필요한 값만 추가·수정하고 기존 설정을 보존한다. 제목·본문·라벨에 사용자 정의 필드를 쓸 수 있다. 기존 Markdown 템플릿은 해당 프로젝트 기준 상대 경로로 지정한다. 사용자가 제공한 형식과 실제 저장소의 라벨명을 먼저 확인한다. 문체·작성 방법은 instructions 문자열 배열에 기록하고, body_template로 본문을 관리 중이면 양식 변경은 그 파일에 반영한다. “이번 이슈에만” 적용할 지시는 해당 초안에서 처리한다. 저장 후 issue-create의 issue-draft 단계 brief를 대상 프로젝트로 조회해 실제로 읽힌 규칙과 변경 파일 경로를 보고한다. 양식 변경만 요청하면 여기서 끝난다.

게시 결과에는 GitHub가 발급한 번호와 URL을 그대로 보고한다. 같은 요청 재시도에는 같은 실행 ID를 유지한다.

예를 들어 `{"title":"[{{kind}}] {{title}}","body":"## 재현\n{{steps}}","labels":["team:app","type:{{kind}}"]}`를 사용하면 초안의 fields에 kind, title, steps를 넣는다. 저장소의 GitHub origin을 따르거나 repository에 OWNER/REPO를 명시한다.

issue_conventions 또는 대상 project.conventions의 issue_templates와 해당 저장소의 유사 이슈를 확인한다. 새 게시 전 같은 증상·인수 조건의 열린 이슈가 있는지 조회하고 후보 URL을 보고한다. 내부 작업 유형을 GitHub 라벨로 자동 변환하지 않는다. 프로젝트에서 사용하는 라벨과 양식만 적용하며, 명시한 사용자 양식과 저장소 규칙이 충돌하면 초안에 차이를 기록한다.
