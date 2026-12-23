---
name: setup
description: Blue Harness의 프로젝트별 기획·정책·설계·구현·리뷰·QA 지침과 산출물 양식, 주 실행기와 역할별 Claude Code·Codex 선택을 설정하거나 Codex 네이티브 에이전트를 프로젝트에 등록한다.
---

사용자가 지정한 Git 프로젝트 또는 초기화한 워크스페이스 루트의 `.blue-harness.json`을 읽고 요청한 키만 갱신한다. `primary`는 `start`가 여는 CLI이고, `agents`는 역할별 재정의다. 유효한 실행기는 `claude`와 `codex`, 역할 키는 설치된 `../../agents/*.md` 파일의 이름이다. 워크플로우의 구현 역할은 developer이며 기존 implementer 설정을 기본값으로 이어받는다. 지정하지 않은 역할은 현재 세션의 CLI를 따른다. 역할 재정의 해제는 해당 키를 제거한다.

예를 들어 “Claude Code를 주로 쓰고 리뷰만 Codex로”라면 아래 구성을 사용한다.

```json
{"primary": "claude", "agents": {"reviewer": "codex"}}
```

이 스킬 기준 `../../scripts/blue.py`의 절대 경로로 대상 프로젝트에서 `python3 "<blue.py>" resolve reviewer --host claude`처럼 결과를 검증한다. Codex 자체의 에이전트 목록에 역할을 등록해 달라는 요청에는 같은 스크립트의 `register-codex`를 사용한다. 같은 이름의 기존 파일이 충돌하면 경로와 차이를 제시한다. Claude Code는 플러그인의 `agents/`를 직접 읽는다.

프로젝트별 GitHub 이슈 제목·본문·라벨 양식 설정 요청은 [issue-management](../issue-management/SKILL.md)에 따라 이슈 담당 프로젝트의 `.blue-harness/issues.json`에 반영한다.

## UI 검토 도구와 스토리보드 생략

기본 `ui_review.design_tool`은 `html`이다. 사용자가 Figma나 Pen을 선택하면 해당 도구로 설정한다. 기존 스타일·UX 패턴이 명확한 표현 변경은 `existing-ux-pattern` 기본 승인 규칙과 실제 원본 근거로 분류하고 QA 전후 대조를 수행한다. 프로젝트가 자체 `preapproved_rules`를 명시하면 그 설정을 적용한다. 동작·화면 흐름이 바뀌거나 해결할 설계 결정이 있으면 스토리보드 검토를 거친다.

## 서비스 Figma 작업 파일 연결

개발자가 작업용 Figma Design URL을 지정하면 대상 프로젝트 `.blue-harness.json`의 `ui_review.design_tool`을 `figma`로, `figma_file`을 해당 URL로 저장한다. 같은 서비스의 여러 저장소에서 공통 파일을 쓰려면 워크스페이스 루트에 한 번 설정한다. 팀 기획 원본, 개인 작업용 파일의 구분을 유지하고 이전 판의 링크를 재작성하지 않는다. 관련 CLI의 원격 Figma MCP 연결과 편집 권한을 확인한다.

## 프로젝트 업무 방식 변경

“앞으로 리뷰에 재현 절차를 넣어 줘”, “이 팀의 설계·QA 양식을 등록해 줘” 같은 요청은 해당 프로젝트의 `.blue-harness/rules.json`에 저장한다. 정책은 원본 소유 프로젝트, 앱·백엔드는 해당 작업 프로젝트를 찾는다. 특정 요청에만 적용할 지시는 그 작업에 전달한다. 이슈 본문·라벨은 기존 issue-management 설정을 사용한다.

1. 기존 규칙과 팀 문서를 읽고 적용 범위를 고른다. 프로젝트 전체는 common, 특정 업무 흐름은 workflows, 역할은 roles, 절차는 skills, 한 흐름의 한 단계는 steps와 `워크플로우/단계` 이름을 쓴다. 워크플로우 이름과 단계는 `workflow list/show`로 확인한다.
2. 지침 본문은 instructions 배열로 쓰거나 instruction_files에 팀 규칙 파일의 프로젝트 상대 경로를 등록한다. reviewer는 기존 REVIEW.md를 자동으로 읽는다. 출력 양식은 template 문자열 또는 프로젝트 상대 경로 template_file, 완료 보고서에서 검사할 항목명은 required_fields 배열이다. 기존 배열에 조항을 추가하는 요청은 현재 값을 유지해 합친다. `python3 "<blue.py>" rules set --project <프로젝트> --scope roles --name reviewer --file <변경 JSON>`처럼 요청받은 키만 전달한다. common에는 --name을 생략한다. 값 null은 그 키를 삭제한다.
3. 단일 역할은 `rules show --project <경로> --role <역할>`, 단계는 `workflow brief <흐름> --step <단계> --project <경로>`로 확인한다. 적용 대상, 변경 파일, 최종 지침·필수 항목을 알려 준다. 규칙 저장만 요청했으면 업무는 실행하지 않는다.

“나에게만”, “내 로컬 설정”이라고 지정한 작업 규칙은 대상 프로젝트에서 rules set --personal을 사용한다. 팀 지침과 개인 지침은 함께 적용한다. 같은 규칙이 충돌하면 상위 팀의 필수 제약을 보존하고 사용자에게 적용 범위를 확인한다. GitHub 담당 이슈를 분류하는 개인 규칙은 skills 범위의 issue-triage에 둔다. 단계 이름과 기준은 개발자에게 받은 표현을 따른다.

개발자가 “이 기획 프로젝트의 시안을 내 전체 시안에 연결해 줘”라고 경로를 주면 해당 워크스페이스에서 `workflow design-link "<원본>"`을 실행한다. .pen에서 상대 자산 폴더를 참조하면 `--assets "<폴더>"`로 함께 지정하거나 시안 전용 폴더를 연결한다. 원격 추적 브랜치·일일 예약 상태, 최초 동기화 결과, 개인용 service.pen의 절대 경로를 알려준다. 수동 갱신만 요청하면 --manual, 현재 작업 사본 기준을 요청하면 --local을 사용한다. 변경자·버전 문의는 workflow design-master, 즉시 갱신은 workflow design-sync로 처리한다.
