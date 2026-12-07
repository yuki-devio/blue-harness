# Blue Harness 저장소

플러그인의 공통 개발 규칙은 `plugins/blue-harness/AGENTS.md`에 있다. 이 저장소를 변경할 때도 해당 규칙을 읽고 적용한다. 역할 정의 원본은 같은 디렉터리의 `agents/*.md`다. Codex의 프로젝트 에이전트는 이 원본에서 생성한다.

검증 명령은 `python3 -m unittest discover -s tests`, `claude plugin validate --strict .`, `claude plugin validate --strict plugins/blue-harness`다. 배포 시 README의 두 설치 절차를 개별 임시 설정 디렉터리에서 확인한다.
