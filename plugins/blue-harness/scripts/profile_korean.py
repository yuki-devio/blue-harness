"""프로젝트에서 발견한 에이전트·훅·GitHub 라벨에 한국어 이름과 설명을 붙인다."""
from pathlib import Path
import re

import activity

# Match both the name and GitHub's default description: owners can redefine a label.
LABELS = {
    "accessibility": ("접근성", "Barrier affecting people with disabilities", "장애가 있는 사용자의 서비스 이용을 가로막는 문제에 붙입니다."),
    "bug": ("버그", "Something isn't working", "기능이 기대한 대로 동작하지 않는 문제에 붙입니다."),
    "documentation": ("문서 개선", "Improvements or additions to documentation", "설명서나 개발 문서를 추가하거나 고칠 때 붙입니다."),
    "duplicate": ("중복", "This issue or pull request already exists", "같은 내용을 다룬 이슈나 PR이 이미 있을 때 붙입니다."),
    "enhancement": ("기능 개선", "New feature or request", "새 기능이나 기존 기능 개선을 요청할 때 붙입니다."),
    "good first issue": ("첫 기여 추천", "Good for newcomers", "처음 참여하는 사람이 맡기 좋은 작업에 붙입니다."),
    "help wanted": ("도움 요청", "Extra attention is needed", "다른 기여자의 도움이 필요한 작업에 붙입니다."),
    "invalid": ("유효성 확인", "This doesn't seem right", "제보 내용이나 전제가 맞는지 다시 확인할 때 붙입니다."),
    "question": ("질문", "Further information is requested", "답변이나 추가 정보가 필요한 이슈에 붙입니다."),
    "wontfix": ("수정 계획 없음", "This will not be worked on", "유지관리자가 작업을 진행하지 않기로 한 항목에 붙입니다."),
}

HOST_EVENTS = {
    "SessionStart": "세션 시작", "SessionEnd": "세션 종료", "SubagentStart": "서브에이전트 시작",
    "SubagentStop": "서브에이전트 종료", "PreToolUse": "도구 호출 전", "PostToolUse": "도구 호출 후",
    "PostToolUseFailure": "도구 호출 실패 후", "UserPromptSubmit": "사용자 요청 제출",
    "Stop": "응답 종료", "Notification": "알림 발생", "PreCompact": "대화 압축 전",
    "PermissionRequest": "권한 요청",
}
GIT_EVENTS = {
    "pre-commit": "커밋 전", "post-commit": "커밋 후", "prepare-commit-msg": "커밋 메시지 준비",
    "commit-msg": "커밋 메시지 검사", "pre-push": "푸시 전", "post-checkout": "체크아웃 후",
    "pre-rebase": "리베이스 전", "post-merge": "병합 후", "post-rewrite": "커밋 이력 재작성 후",
    "pre-merge-commit": "병합 커밋 전", "applypatch-msg": "패치 메시지 검사", "pre-applypatch": "패치 적용 전",
}


def localized_record(record, title, explanation):
    override = record.get("korean", {})
    return dict(record, title=override.get("name") or title, explanation=override.get("description") or explanation)


def display_rows(record):
    kind, path, summary = (record[k] for k in ("kind", "path", "summary"))
    if kind == "GitHub 라벨":
        known = LABELS.get(path.casefold())
        title = known[0] if known else path
        if known and summary.strip().casefold() == known[1].casefold():
            explanation = known[2]
        elif re.search("[가-힣]", summary):
            explanation = summary
        elif summary:
            explanation = f"이 저장소에서 ‘{title}’ 항목을 분류하는 라벨입니다. 등록 설명: {summary}"
        else:
            explanation = f"이 저장소에서 ‘{title}’ 항목을 분류합니다. 등록된 설명이 없습니다."
        return [localized_record(record, title, explanation)]
    if kind in {"에이전트", "스킬"}:
        fields = dict(re.findall(r"(?:^| · )(name|description): (.*?)(?= · (?:name|description|title|paths|globs): |$)", summary))
        file = Path(path)
        key = fields.get("name", "").strip('"\'') or (file.parent.name if kind == "스킬" else file.stem.split(".agent")[0])
        role = key[5:] if key.startswith("blue_") else key
        labels = activity.AGENTS if kind == "에이전트" else activity.SKILLS
        title = labels.get(role, role) + " " + kind
        description = fields.get("description", summary if not fields else "").strip('"\'')
        if not re.search("[가-힣]", description):
            description = f"프로젝트에 등록된 {title}입니다." + (" 원본 설명: " + description if description else "")
        return [localized_record(record, title, description)]
    if kind == "훅 설정":
        rows = []
        events = record.get("hook_events")
        if events is None:  # Snapshots produced before hooks had structured event fields.
            events = []
            for text in summary.split(" / "):
                match = re.fullmatch(r"([\w.-]+) \((\d+)개\)(?: · 대상 (.+))?", text)
                if match:
                    key, count, matcher = match.groups()
                    events.append(dict(event=key, count=count, matchers=[matcher] if matcher else []))
        for event in events:
            key = event["event"]
            name = HOST_EVENTS.get(key, key)
            description = f"{name} 시점에 등록된 훅 그룹 {event['count']}개를 호출합니다."
            if event["matchers"]:
                description += " 적용 대상: " + ", ".join(event["matchers"])
            if event.get("purpose"):
                description += " " + event["purpose"]
            rows.append(dict(record, title=name + " 훅", explanation=description, summary=key, source=key + " · " + path))
        if rows:
            return rows
    if kind == "Git 훅":
        name = GIT_EVENTS.get(Path(path).name, Path(path).name)
        description = f"{name} 시점에 Git이 호출하는 프로젝트 스크립트입니다."
        if summary and not summary.endswith("시점에 호출하는 프로젝트 훅"):
            description += " " + summary
        return [localized_record(record, name+" 훅", description)]
    if kind == "최근 이슈":
        summary = "적용 라벨: " + summary if summary else "적용된 라벨이 없습니다."
    return [localized_record(record, path, summary)]
