"""저장된 실행 이벤트를 터미널에 표시하고 작업일지를 만든다."""
from datetime import datetime, timezone
from functools import lru_cache, partial
from pathlib import Path
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import sys
import time

import workers
import workspace


COORDINATOR = "@coordinator "

AGENTS = {
    "frontend": "웹 프론트엔드", "backend": "백엔드", "app": "앱",
    "harness-auditor": "하네스 정기점검",
    "ui-ux": "UI/UX 설계", "ui-ux-reviewer": "UI/UX 검증",
    "router": "업무 분류", "specification": "기획·명세", "policy": "정책 원본 편집",
    "architect": "기술 설계", "planner": "작업 계획", "preflight": "구현 전 점검",
    "bug-analysis": "버그 분석", "developer": "개발", "implementer": "단일 작업 구현", "reviewer": "리뷰", "pr-reviewer": "PR 리뷰 에이전트", "qa": "품질 검증",
}
SKILLS = {
    "issue-triage": "담당 이슈 분류", "health-check": "하네스 사용 점검",
    "ui-ux-review": "화면·상태 비교", "ui-ux-validation": "화면·동작 독립 검증",
    "root-cause-analysis": "원인 분석", "impact-analysis": "영향 분석", "decision-request": "사용자 결정 요청", "policy-change": "정책 편집",
    "documentation-update": "관련 문서 갱신", "plan-generation": "작업 계획 작성",
    "issue-management": "이슈 작성·등록", "implement-step": "작업 단위 구현", "code-review": "변경분 리뷰",
    "orchestrate": "세션 조정", "pr-review": "GitHub PR 리뷰", "qa-testing": "인수 조건 검증", "init": "워크스페이스 초기화", "setup": "실행기 설정",
    "activity": "실행 관찰", "deliver": "전체 작업 진행", "route": "단일 역할 배정",
    "policy": "정책 변경 요청", "orca-workflow": "Orca 작업 배정",
}
WORKFLOWS = {
    "issue-triage": "담당 이슈 분류", "health-check": "하네스 정기점검",
    "ui-review": "화면 시안 검토",
    "auto": "업무 자동 분류", "issue-create": "GitHub 이슈 등록", "feature-request": "신규 기능 기획",
    "policy-change": "정책 변경", "technical-change": "기술 설계 변경", "implementation": "구현",
    "regression-test": "회귀 비교", "investigation": "원인 조사", "bug-fix": "버그 수정", "decision-resolution": "사용자 결정 반영", "recovery": "중단 작업 복구",
}
STEPS = {
    "retrospective": "에이전트 회고",
    "implement-backend": "백엔드 구현", "implement-frontend": "웹 프론트엔드 구현", "implement-app": "앱 구현",
    "triage": "담당 작업 범위 분류", "audit": "지침·컨텍스트 점검",
    "ui-design-review": "시안 독립 검증", "ui-preview": "실제 화면·시안 비교", "ui-approval": "화면 시안 승인", "ui-sync-choice": "팀 시안 반영 선택", "ui-sync": "팀 시안 원본 갱신",
    "ui-flow": "사용자 흐름 설계", "implementation-design": "API·로직 설계", "implementation-plan": "구현 계획 작성",
    "policy-handoff": "정책 반영 후 구현 복귀", "impact": "영향 분석", "route": "요청 분류", "policy": "정책 원본 편집", "design": "기술 설계",
    "acceptance": "인수 조건 갱신", "plan": "작업 계획", "review": "변경분 리뷰",
    "issue-draft": "이슈 초안 작성", "issue-publish": "GitHub 이슈 게시", "reproduce": "버그 재현", "regression-baseline": "변경 전 기준 검사",
    "decision": "사용자 결정", "options": "선택지 정리", "implement": "구현", "inspect": "복구 점검",
    "diagnose": "원인 조사", "preflight": "구현 전 점검", "qa": "품질 검증", "requirements": "요구사항 작성", "resume-plan": "재개 계획",
}
RUNTIMES = {"claude": "Claude Code", "codex": "Codex"}
ORCA_EVENTS = {"approval_required": "사람 승인 요청", "auto_rework": "자동 재작업", "started": "시작", "waiting": "대기", "completed": "완료", "failed": "실패"}


@lru_cache(maxsize=None)
def skill_description(skill):
    if skill not in SKILLS:
        return ""
    path = Path(__file__).resolve().parents[1] / "skills" / skill / "SKILL.md"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("description: "):
                return line[len("description: "):]
    except OSError:
        pass
    return ""


def assignment(role, skill, runtime, explain):
    agent = AGENTS.get(role, role)
    label = f"{agent} 에이전트 ({role})"
    if skill and skill != "없음":
        label += f" · {SKILLS.get(skill, skill)} 스킬 ({skill})"
    else:
        label += " · 지정 스킬 없음"
    label += " · " + RUNTIMES.get(runtime, runtime)
    description = skill_description(skill) if explain else ""
    return label + ("\n    " + description if description else "")


def readable(line):
    # Format at read time so old databases and events from older runners work too.
    header, separator, message = line.partition(" | ")
    fields = header.split(" ", 2)
    if not separator or len(fields) != 3:
        return line
    stamp, run_id, source = fields
    try:
        clock = datetime.fromisoformat(stamp.strip("[]")).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return line
    title = {"run": "단일 역할", "session": "호스트 세션"}.get(source, WORKFLOWS.get(source, source) + " 워크플로우")
    prefix = f"[{clock}] {title} · {run_id}"
    if message.startswith(COORDINATOR):
        info = json.loads(message[len(COORDINATOR):])
        return prefix + " · Orca 오케스트레이터 " + ORCA_EVENTS.get(info["state"], info["state"]) + " · " + info["task"]
    if message.startswith(workers.PREFIX):
        return prefix + " · " + workers.render(json.loads(message[len(workers.PREFIX):]), assignment, STEPS, AGENTS, RUNTIMES)
    parts = message.split(" | ")
    action = ""
    if len(parts) == 4 and parts[0].startswith("오케스트레이터 → ") and parts[2].startswith("스킬 "):
        role = parts[0].split(" → ", 1)[1]
        step, skill, runtime = parts[1], parts[2][3:], parts[3]
        action = "오케스트레이터 배정"
    elif len(parts) == 6 and parts[1].startswith("Orca → ") and parts[3].startswith("스킬 "):
        dispatch, role = parts[0], parts[1].split(" → ", 1)[1]
        step, skill, runtime = parts[2].split("/")[-1], parts[3][3:], parts[4]
        action = f"Orca {ORCA_EVENTS.get(parts[5], parts[5])} · 배정 {dispatch}"
    elif source == "run" and len(parts) >= 4 and parts[0].startswith("단일 역할 ") and parts[1].startswith("스킬 "):
        role, skill, runtime = parts[0][len("단일 역할 "):], parts[1][3:], parts[2]
        state = " | ".join(parts[3:])
        return f"{prefix} · {state}\n    " + assignment(role, skill, runtime, state == "호출")
    if action:
        phase = STEPS.get(step, step)
        explain = action == "오케스트레이터 배정" or parts[-1] == "started"
        return f"{prefix} · {phase} 단계 · {action}\n    " + assignment(role, skill, runtime, explain)
    step, space, transition = message.partition(" ")
    if step in STEPS and space:
        message = f"{STEPS[step]} 단계 {transition}"
    elif message.startswith("재작업 → "):
        target = message.split(" → ", 1)[1]
        message = f"재작업 → {STEPS.get(target, target)} 단계"
    elif message.startswith("업무 분류 → "):
        target = message.split(" → ", 1)[1]
        message = "업무 분류 → " + WORKFLOWS.get(target, target)
    return f"{prefix} · {message}"


def line_for(run_id, source, message):
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return f"[{stamp}] {run_id} {source} | {message}"


def external_event(db, run_id, source, message, stream=None, quiet=False):
    line = line_for(run_id, source, message)
    with db:
        db.execute("INSERT INTO events(run,message) VALUES(?,?)", (run_id, line))
    if not quiet:
        print(readable(line), file=stream or sys.stdout, flush=True)


def from_worker(line, worker):
    if not worker:
        return True
    _, _, payload = line.partition(" | ")
    return payload.startswith(workers.PREFIX) and json.loads(payload[len(workers.PREFIX):]).get("worker") == worker


def follow(db, run_id=None, worker=None):
    # An ID replays its history and tails it; without one, start at subscription time.
    cursor = 0 if run_id or worker else db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
    print("Blue Harness 실행 관찰 중 · 종료 Ctrl-C", flush=True)
    try:
        while True:
            sql = "SELECT seq,message FROM events WHERE seq>?"
            args = [cursor]
            if run_id:
                sql += " AND run=?"
                args.append(run_id)
            for cursor, line in db.execute(sql + " ORDER BY seq", args):
                if from_worker(line, worker):
                    print(readable(line), flush=True)
            time.sleep(0.5)
    except KeyboardInterrupt:
        return


def latest_run(db):
    row = db.execute("SELECT run FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    return row[0] if row else None


def document_path(runtime, run_id):
    if re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", run_id):
        name = run_id
    else:
        # Includes external IDs with slashes, colons, Unicode or long names.
        name = "external-" + hashlib.sha256(run_id.encode()).hexdigest()
    return runtime / "journals" / (name + ".md")


def save_document(db, root, run_id, observed=None):
    path = document_path(workspace.runtime_dir(root), run_id)
    if path.parent.is_symlink():
        raise ValueError(f"작업일지 폴더가 심볼릭 링크입니다: {path.parent}")
    path.parent.mkdir(exist_ok=True)
    # Serialize snapshots for this run. An older Orca writer cannot overwrite a newer one.
    lock = path.with_suffix(".lock")
    with os.fdopen(os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as stream:
            temp = Path(stream.name)
            try:
                import reports
                import task_folders
                run, events = journal_snapshot(db, root, run_id, observed)
                if run and not observed:
                    reports.unpack(db, run)
                write_journal(run_id, run, events, stream, compact=True)
                stream.flush()
                temp.replace(path)
                task_folders.publish(db, path.parent.parent, run_id, run, events)
            finally:
                temp.unlink(missing_ok=True)
    return path


def refresh_document(db, root, run_id):
    try:
        return save_document(db, root, run_id)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"작업일지 갱신 실패 · {error} · workflow journal {run_id} --save 로 재생성하세요.", file=sys.stderr)


def timeline_entry(line):
    header, sep, message = line.partition(" | ")
    if sep and message.startswith(workers.PREFIX):
        data = json.loads(message[len(workers.PREFIX):])
        if data["state"] == "도구 호출":
            return None
        stamp = datetime.fromisoformat(header.partition("]")[0].lstrip("[")).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        role = AGENTS.get(data.get("role"), data.get("role") or "코디네이터")
        role = role + " 에이전트" if data.get("role") else role
        phase = STEPS.get(data.get("step"), data.get("step"))
        fields = [stamp, role, *([phase] if phase else []), workers.state_label(data["state"])]
        if data.get("skill"):
            fields.append(SKILLS.get(data["skill"], data["skill"]) + " 스킬")
        if data.get("detail"):
            fields.append(data["detail"])
        return " · ".join(fields)
    return readable(line)


ISSUE_LINK = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/issues/(\d+)(?:#[\w-]+)?")


def node(title, detail=""):
    return dict(title=title, notes=[detail] if detail else [], children=[])


def execution_tree(run_id, run, events):
    """Group observed workers by actual assignment, routing decision and policy interruption."""
    orca = run_id.startswith("orca:")
    root_title = "Orca 오케스트레이터" if orca else ("로컬 오케스트레이터" if run else "호스트 세션")
    root = node(root_title)
    assignments, phases = {}, {}
    deferred = []
    last_router = active_router = None
    links = {}

    def remember_links(text):
        for match in ISSUE_LINK.finditer(text):
            links[match[0]] = f"{match[1]}/{match[2]}#{match[3]}"

    if run and run.get("work_issue"):
        remember_links(run["work_issue"])
    for line in events:
        header, _, message = line.partition(" | ")
        source = header.rsplit(" ", 1)[-1]
        if message.startswith(COORDINATOR):
            data = json.loads(message[len(COORDINATOR):])
            root["notes"].append("Orca Run " + ORCA_EVENTS.get(data["state"], data["state"]) + " · " + data["task"])
            continue
        if not message.startswith(workers.PREFIX):
            parts = message.split(" | ")
            if len(parts) == 4 and parts[0].startswith("오케스트레이터 → "):
                role = parts[0].split(" → ", 1)[1]
                item = node(AGENTS.get(role, role) + " 에이전트", readable(line).split("\n", 1)[-1])
                (active_router or root)["children"].append(item)
                if role == "router":
                    last_router = item
            elif len(parts) == 6 and parts[1].startswith("Orca → "):
                dispatch = parts[0]
                if dispatch not in assignments:
                    role = parts[1].split(" → ", 1)[1]
                    assignments[dispatch] = node(AGENTS.get(role, role) + " 에이전트", "Dispatch " + dispatch)
                    root["children"].append(assignments[dispatch])
                assignments[dispatch]["notes"].append(readable(line))
            elif message.startswith("업무 분류 →") and last_router:
                active_router = last_router
                active_router["notes"].append(message)
            if message.startswith(("오케스트레이터 시작", "오케스트레이터 재개", "사용자 정책 결정 승인",
                                   "정책 리뷰 완료", "GitHub", "로컬 워크플로우 완료", "실행 취소", "중단")):
                if not message.startswith("GitHub"):
                    root["notes"].append(message)
                remember_links(message)
            continue
        data = json.loads(message[len(workers.PREFIX):])
        key = data["worker"]
        state = data["state"]
        if state == "도구 호출":
            continue
        if key not in assignments:
            role = data.get("role")
            title = AGENTS.get(role, role or workers.KINDS.get(data["kind"], "워커"))
            item = node(title + (" 에이전트" if role else ""))
            skill = data.get("skill")
            item["notes"].append(" · ".join(filter(None, (
                WORKFLOWS.get(source, source), STEPS.get(data.get("step"), data.get("step")), role,
                (SKILLS.get(skill, skill) + " 스킬 (" + skill + ")") if skill else "",
                RUNTIMES.get(data.get("runtime"), data.get("runtime")), "워커 " + key))))
            loc = data.get("location")
            if loc:
                item["notes"].append(workers.describe_location(loc))
            parent = assignments.get(data.get("routed_by")) or assignments.get(data.get("parent")) or active_router or root
            phase = data.get("policy_phase")
            if phase:
                if phase not in phases:
                    phases[phase] = node("정책 변경 · " + data["policy_topic"], "승인된 결정 · " + data["policy_reason"])
                    (assignments.get(data.get("requested_by")) or parent)["children"].append(phases[phase])
                parent = phases[phase]
            parent["children"].append(item)
            if data.get("routed_by") and data["routed_by"] not in assignments and not phase:
                deferred.append((parent, item, data["routed_by"]))
            assignments[key] = item
        item = assignments[key]
        detail = data.get("detail", "")
        item["notes"].append(workers.state_label(state) + (" · " + detail if detail else ""))
        if data.get("issue_url"):
            remember_links(data["issue_url"])
            label = links.get(data["issue_url"].rstrip("/"))
            if label and "연결 이슈 · " + label not in item["notes"]:
                item["notes"].append("연결 이슈 · " + label)
        for policy in data.get("delivered", []):
            item["notes"].append("정책 인계 수신 · " + policy["decision"])
            if policy.get("summary"):
                item["notes"].append("전달한 변경 내용 · " + policy["summary"])
            if policy.get("source"):
                item["notes"].append("전달한 원본 · " + policy["source"])
            if policy.get("issue_comment"):
                item["notes"].append("작업 이슈 댓글 · " + policy["issue_comment"])
                remember_links(policy["issue_comment"])
        if data.get("role") == "router" and state.startswith("업무 분류 →"):
            active_router = item
    # Concurrent Orca dispatches can report the child before the parent.
    def contains(item, target):
        return item is target or any(contains(child, target) for child in item["children"])

    for previous, child, parent_id in deferred:
        parent = assignments.get(parent_id)
        if parent and not contains(child, parent):
            previous["children"] = [sibling for sibling in previous["children"] if sibling is not child]
            parent["children"].append(child)
        else:
            child["notes"].append("보고된 상위 Dispatch · " + parent_id)
    if orca and not root["notes"]:
        root["notes"].append("기록된 Orca Dispatch 기준")
    return root, links


def write_tree(write, item, depth=0):
    indent = "    " * depth
    write(indent + "- **" + item["title"].replace("\n", " ") + "**")
    for note in item["notes"]:
        write(indent + "    - " + note.replace("\n", " "))
    for child in item["children"]:
        write_tree(write, child, depth + 1)


def journal(db, root, run_id, observed, stream=None, compact=False):
    write = partial(print, file=stream or sys.stdout)
    if run_id is None:
        run_id = latest_run(db)
        if not run_id:
            write("이 워크스페이스에 기록된 Blue Harness 실행이 없습니다.")
            return
    run, events = journal_snapshot(db, root, run_id, observed)
    if run and not observed:
        import reports
        reports.unpack(db, run)
    write_journal(run_id, run, events, stream, compact)


def journal_snapshot(db, root, run_id, observed):
    db.execute("BEGIN")
    try:
        local = db.execute("SELECT data FROM runs WHERE id=?", (run_id,)).fetchone()
        run = (observed(db, root, run_id) if observed else json.loads(local[0])) if local else None
        events = [row[0] for row in db.execute("SELECT message FROM events WHERE run=? ORDER BY seq", (run_id,))]
    finally:
        db.rollback()
    if not events and not run:
        raise ValueError(f"실행 기록을 찾을 수 없습니다: {run_id}")
    return run, events


def write_structure(write, run_id, run, events):
    tree, links = execution_tree(run_id, run, events)
    write("\n## 실행 및 인계 구조\n")
    write_tree(write, tree)
    if links:
        write("\n## 관련 이슈\n")
        for url, label in links.items():
            write(f"- [{label}]({url})")


def needs_approval(run):
    if not run or run.get("state") != "waiting":
        return False
    # Older coordinators paused on rework escalation without setting the approval flag.
    history = run.get("history") or []
    return bool(run.get("approval") or (history and history[-1].get("status") == "rework"))


def approval_prompt(run):
    """Describe an approval actually requested by the producing coordinator."""
    if not run or run.get("state") != "waiting" or not run.get("approval"):
        return ""
    if (run.get("current") or {}).get("step") == "ui-approval":
        return run["reason"] + "\n승인은 /approve 또는 승인, 수정 요청은 의견을 입력하세요."
    history = run.get("history") or []
    last = history[-1] if history else {}
    if last.get("status") == "rework" and last.get("step") == "ui-design-review":
        return "시안이 검증을 세 차례 재시도한 뒤에도 수정이 필요합니다. A. 수정 방향을 입력해 새 시안으로 재검증  B. 실행 취소"
    if last.get("status") == "rework":
        return "재작업 확인이 필요합니다. A. 수정 근거를 입력하고 같은 단계를 재검토  B. 실행 취소"
    source = last.get("question") or last.get("reason") or run.get("reason") or "진행할 결정을 알려주세요."
    options = last.get("options") or []
    return source + "".join(f"  {chr(65+i)}. {value}" for i, value in enumerate(options))


def waiting_label(run):
    if not run or run.get("state") != "waiting":
        return None
    if run.get("approval"):
        return "approval_required" if run.get("question_shown") else "question_pending"
    if needs_approval(run):
        return "rework_check"
    return None


def write_journal(run_id, run, events, stream, compact):
    write = partial(print, file=stream or sys.stdout)
    write(f"# Blue Harness 작업일지 · {run_id}")
    if run:
        parent = run.get("policy_return") or run
        write(f"\n워크플로우 `{WORKFLOWS.get(run['workflow'], run['workflow'])}` · 상태 `{run['state']}`")
        write("\n## 요청\n\n" + parent["task"])
        if run.get("ui_preview"):
            review = run["ui_preview"]
            write("\n## 화면 시안")
            write(f"\n[{review['version']} · {review['status']}]({Path(review['path']).as_uri()})")
            for check in run.get("history", []):
                report = check.get("validation")
                if report:
                    write(f"\n### 시안 검증 · {report['revision'][:12]} · {check['status']}")
                    for state, result in report["checks"].items():
                        write(f"- {state} · {result}")
                    for ref in report["comparisons"]:
                        write(f"- {ref['service']} · {ref['observation']} · {ref['source']}")
                    for issue in report["findings"]:
                        write(f"- {issue['state']} · {issue['problem']} → {issue['fix']}")
        if run.get("retrospective"):
            write(f"\n[에이전트 회고 보고서](../reports/{run['retrospective']}.html)")
        if run.get("implementation_plan"):
            write("\n## 로컬 구현 계획")
            for n, step in enumerate(run["implementation_plan"], 1):
                write(f"{n}. {step['task']} · 검증: {step['verify']}")
        if run.get("work_issue"):
            write("\n작업 이슈 · " + run["work_issue"])
        if approval_prompt(run):
            write("\n" + ("사람 승인 요청" if run.get("question_shown") else "질문 전달 대기") + " · " + approval_prompt(run))
        if run.get("reason"):
            write("\n현재 상태의 사유 · " + run["reason"])
        for policy in run.get("applied_policies", []):
            write("\n## 반영된 정책 · " + policy["topic"])
            write("\n- 승인된 결정 · " + policy["decision"])
            write("- 원본 · " + policy["source"] + " · " + str(policy["locator"]))
            write("- 수정 결과 · " + policy["summary"])
            if policy.get("issue_comment"):
                write("- [GitHub 결정 댓글](" + policy["issue_comment"] + ")")
    if compact:
        write_structure(write, run_id, run, events)
    write("\n## 실행 순서\n")
    for event in events:
        if compact:
            entry = timeline_entry(event)
            if entry:
                write("- " + entry.replace("\n", " "))
        else:
            write("    " + readable(event).replace("\n", "\n    "))
    if not compact:
        write_structure(write, run_id, run, events)
    if run and run["history"]:
        write("\n## 단계 결과")
        for item in run["history"]:
            write(f"\n### {STEPS.get(item['step'], item['step'])} · {item['status']}")
            if item.get("document"):
                write(f"\n[단계 보고서 열기](../reports/{item['document']}.html)")
            if item.get("summary"):
                write("\n" + item["summary"])
            for evidence in item.get("evidence", []):
                write("\n- " + evidence)
            if item.get("report"):
                write("\n    " + json.dumps(item["report"], ensure_ascii=False))
            if item.get("issue"):
                write("\n" + item["issue"]["url"])
