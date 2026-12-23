"""호스트가 보낸 서브에이전트 시작·종료와 도구 이름을 기록한다."""
import json
import os
from pathlib import Path
import shlex
import sqlite3
import sys

import activity
import workflow
import workers
import workspace
import profiles


def recording_root(directory, loc):
    # A linked tree outside the workspace can still report to its main checkout.
    for path in (directory, loc.get("main"), loc.get("tree")):
        if path:
            candidate = Path(path)
            root = workspace.find_root(candidate)
            if root:
                return root
            if (workspace.runtime_dir(candidate) / "workflows.sqlite3").is_file():
                return candidate
    return None


def shell_action(command):
    # Show recognizable operations while keeping the command and its arguments private.
    if not isinstance(command, str):
        return ""
    try:
        parts = shlex.split(command)
    except ValueError:
        return ""
    if not parts:
        return ""
    program = Path(parts[0]).name
    if program in {"pytest", "jest", "vitest"} or (program.startswith("python") and parts[1:3] in (["-m", "unittest"], ["-m", "pytest"])):
        return "테스트 실행"
    if program in {"npm", "pnpm", "yarn", "flutter", "cargo", "go"} and parts[1:2] == ["test"]:
        return "테스트 실행"
    if program in {"rg", "grep", "find"}:
        return "파일·내용 검색"
    if program == "git" and parts[1:2] in (["status"], ["diff"], ["log"], ["show"]):
        return "Git 변경·이력 확인"
    return ""


def tool_detail(name, arguments):
    labels = {"Bash": "셸 명령 실행", "exec_command": "셸 명령 실행", "Read": "파일 읽기",
              "Edit": "파일 수정", "Write": "파일 작성", "Grep": "내용 검색", "Glob": "파일 검색",
              "apply_patch": "패치 적용", "Skill": "스킬 호출", "Agent": "에이전트 배정 요청",
              "Task": "에이전트 배정 요청", "spawn_agent": "에이전트 배정 요청"}
    detail = labels.get(name, "도구 호출") + " (" + name + ")"
    if name in ("Bash", "exec_command"):
        target = shell_action(arguments.get("command") or arguments.get("cmd"))
    elif name in ("Read", "Edit", "Write"):
        target = arguments.get("file_path")
    elif name == "Skill":
        target = arguments.get("skill")
    elif name in ("Task", "Agent"):
        target = arguments.get("description")
    else:
        target = None
    return detail + (" · " + workers.compact(target) if target else "")


def report(event):
    state = event.get("hook_event_name")
    phase = {"SubagentStart": "시작", "PreToolUse": "도구 호출", "SubagentStop": "종료"}.get(state)
    session = event.get("session_id")
    if not phase or not session or not event.get("cwd"):
        return
    observer = json.loads(os.environ.get("BLUE_HARNESS_OBSERVER") or "{}")
    native = event.get("agent_id")
    name = event.get("tool_name", "")
    if not native and not observer and name not in {"Agent", "Task", "spawn_agent"} and not name.startswith("mcp__"):
        return
    directory = Path(event["cwd"]).resolve()
    if not os.environ.get(profiles.SCOPE_ENV):
        profiles.pin(profiles.detect(directory), directory)
    loc = workers.location(directory)
    root = Path(observer["root"]) if observer else recording_root(directory, loc)
    if not root:
        return
    runtime = "codex" if "turn_id" in event or os.environ.get("PLUGIN_ROOT") else "claude"
    run_id = observer.get("run", "session:" + session)
    source = observer.get("source", "session")
    parent = observer.get("worker", {})
    if native:
        profile = event.get("agent_type") or ""
        role = profile.rsplit(":", 1)[-1]
        if role.startswith("blue_"):
            role = role[5:]
        worker = dict(kind="native", worker=native, role=role or None, runtime=runtime,
                      step=parent.get("step"), parent=parent.get("worker", session))
    elif parent:
        worker = parent
    else:
        worker = dict(kind="session", worker=session, runtime=runtime)
    detail = tool_detail(name, event.get("tool_input") or {}) if state == "PreToolUse" else ""
    # The caller receives no stdout, permission decision, or additional instructions.
    db = workflow.database(root)
    try:
        activity.external_event(db, run_id, source, workers.message(worker, phase, detail, location=loc, tool=name), quiet=True)
    finally:
        db.close()


if __name__ == "__main__":
    try:
        report(json.load(sys.stdin))
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error) as error:
        print(f"Blue Harness 관찰 기록 생략 · {type(error).__name__}", file=sys.stderr)
