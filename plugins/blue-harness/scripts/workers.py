"""Worker activity shared by the CLI, Orca announcements and native host hooks."""
import json
from pathlib import Path
import subprocess

PREFIX = "@worker "
KINDS = {"cli": "별도 CLI 워커", "orca": "Orca 워커", "native": "네이티브 서브에이전트", "session": "주 세션"}


def compact(value, limit=220):
    return " ".join(str(value or "").split())[:limit]


def git(folder, *args):
    result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)
    return result.stdout.rstrip("\n") if result.returncode == 0 else ""


def location(folder):
    folder = Path(folder).resolve()
    top = git(folder, "rev-parse", "--show-toplevel")
    if not top:
        return {"directory": str(folder)}
    # The first Git worktree is the main tree; Git quotes paths unless -z is used.
    first = git(folder, "worktree", "list", "--porcelain", "-z").split("\0", 1)[0]
    main = first[len("worktree "):] if first.startswith("worktree ") else ""
    branch = git(folder, "branch", "--show-current") or git(folder, "rev-parse", "--short", "HEAD")
    return dict(directory=str(folder), tree=top, main=main, branch=branch)


def describe_location(loc):
    if not loc.get("tree"):
        return f"작업 폴더 {loc['directory']} · Git 워크트리 미확인"
    kind = "기본 워크트리" if loc["main"] == loc["tree"] else "별도 워크트리"
    label = f"{kind} {loc['tree']} · {loc['branch'] or '브랜치 미확인'}"
    if loc["tree"] != loc["directory"]:
        label += f" · 작업 폴더 {loc['directory']}"
    return label


def message(worker, state, detail="", **extra):
    data = dict(worker, state=state, detail=compact(detail), **extra)
    return PREFIX + json.dumps(data, ensure_ascii=False)


def state_label(state):
    if state.startswith("재작업 → "):
        return "자동 " + state
    return {"대기 · decision": "결정 필요", "대기 · blocked": "차단",
            "재작업 확인 필요": "재작업 확인 대기"}.get(state, state)


def render(data, assignment, steps, agents, runtimes):
    state = state_label(data["state"])
    step = steps.get(data.get("step"), data.get("step"))
    header = (f"{step} 단계 · " if step else "") + state
    lines = [header]
    if data["kind"] == "native":
        if data.get("role"):
            role = data["role"]
            label = agents[role] + " 에이전트" if role in agents else role
            lines.append(label + " · " + runtimes.get(data["runtime"], data["runtime"]))
    elif data.get("role"):
        lines.append(assignment(data["role"], data.get("skill"), data.get("runtime"), data.get("explain", False)))
    identity = KINDS[data["kind"]] + " " + data["worker"]
    if data.get("parent"):
        identity += " · 상위 " + data["parent"]
    lines.append(identity)
    if data.get("location"):
        lines.append(describe_location(data["location"]))
    if data.get("detail"):
        lines.append(data["detail"])
    return "\n    ".join(lines)
