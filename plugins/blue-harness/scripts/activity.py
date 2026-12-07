"""Terminal views over persisted harness events, including older local runs."""
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
import json
import sys
import time

import workers


AGENTS = {
    "router": "업무 분류", "specification": "기획·명세", "policy": "정책 원본 편집",
    "architect": "기술 설계", "planner": "작업 계획", "preflight": "구현 전 점검",
    "developer": "개발", "implementer": "단일 작업 구현", "reviewer": "리뷰", "qa": "품질 검증",
}
SKILLS = {
    "impact-analysis": "영향 분석", "decision-request": "사용자 결정 요청", "policy-change": "정책 편집",
    "documentation-update": "관련 문서 갱신", "plan-generation": "작업 계획 작성",
    "issue-management": "이슈 작성·등록", "implement-step": "작업 단위 구현", "code-review": "변경분 리뷰",
    "orchestrate": "세션 조정", "pr-review": "GitHub PR 리뷰", "qa-testing": "인수 조건 검증", "init": "워크스페이스 초기화", "setup": "실행기 설정",
    "activity": "실행 관찰", "deliver": "전체 작업 진행", "route": "단일 역할 배정",
    "policy": "정책 변경 요청", "orca-workflow": "Orca 작업 배정",
}
WORKFLOWS = {
    "auto": "업무 자동 분류", "issue-create": "GitHub 이슈 등록", "feature-request": "신규 기능 기획",
    "policy-change": "정책 변경", "technical-change": "기술 설계 변경", "implementation": "구현",
    "bug-fix": "버그 수정", "decision-resolution": "사용자 결정 반영", "recovery": "중단 작업 복구",
}
STEPS = {
    "policy-handoff": "정책 반영 후 구현 복귀", "impact": "영향 분석", "route": "요청 분류", "policy": "정책 원본 편집", "design": "기술 설계",
    "acceptance": "인수 조건 갱신", "plan": "작업 계획", "review": "변경분 리뷰",
    "issue-draft": "이슈 초안 작성", "issue-publish": "GitHub 이슈 게시", "reproduce": "버그 재현",
    "decision": "사용자 결정", "options": "선택지 정리", "implement": "구현", "inspect": "복구 점검",
    "preflight": "구현 전 점검", "qa": "품질 검증", "requirements": "요구사항 작성", "resume-plan": "재개 계획",
}
RUNTIMES = {"claude": "Claude Code", "codex": "Codex"}
ORCA_EVENTS = {"started": "시작", "waiting": "대기", "completed": "완료", "failed": "실패"}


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


def journal(db, root, run_id, observed):
    if run_id is None:
        row = db.execute("SELECT run FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        if not row:
            print("이 워크스페이스에 기록된 Blue Harness 실행이 없습니다.")
            return
        run_id = row[0]
    # Read the state and timeline in one snapshot, including during execution.
    db.execute("BEGIN")
    try:
        local = db.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone()
        run = observed(db, root, run_id) if local else None
        events = [row[0] for row in db.execute("SELECT message FROM events WHERE run=? ORDER BY seq", (run_id,))]
    finally:
        db.rollback()
    if not events and not run:
        raise ValueError(f"실행 기록을 찾을 수 없습니다: {run_id}")
    print(f"# Blue Harness 작업일지 · {run_id}")
    if run:
        print(f"\n워크플로우 `{run['workflow']}` · 상태 `{run['state']}`")
        print("\n## 요청\n\n" + run["task"])
    print("\n## 실행 순서\n")
    for event in events:
        print("    " + readable(event).replace("\n", "\n    "))
    if run and run["history"]:
        print("\n## 단계 결과")
        for item in run["history"]:
            print(f"\n### {item['step']} · {item['status']}")
            if item.get("summary"):
                print("\n" + item["summary"])
            for evidence in item.get("evidence", []):
                print("\n- " + evidence)
            if item.get("report"):
                print("\n    " + json.dumps(item["report"], ensure_ascii=False))
            if item.get("issue"):
                print("\n" + item["issue"]["url"])
