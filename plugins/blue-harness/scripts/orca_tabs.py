"""Give a verified Orca coordinator or worker tab a short, human-readable title."""
import json
import os
import platform
import re
import subprocess
import sys
import unicodedata

import activity


def command(*args):
    executable = os.environ.get("ORCA_CLI_COMMAND")
    if not executable:
        wsl = sys.platform == "linux" and "microsoft" in platform.release().lower()
        executable = "orca-ide" if wsl else ("orca-dev" if os.environ.get("ORCA_DEV_REPO_ROOT") else "orca")
    timeout = 30 if args[:2] == ("terminal", "create") else 5
    proc = subprocess.run([executable, *args, "--json"], capture_output=True, text=True, timeout=timeout)
    if proc.returncode:
        raise ValueError("Orca CLI 연결 또는 명령을 확인하세요.")
    reply = json.loads(proc.stdout)
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        raise ValueError("Orca가 요청을 확인하지 못했습니다.")
    return reply.get("result")


def title(role, label, issue):
    text = " ".join("".join(c for c in label if not unicodedata.category(c).startswith("C") or c.isspace()).split())
    number = issue.rstrip("/").rsplit("/", 1)[-1] if issue else ""
    if number:
        text = re.sub(rf"^#{number}(?:\s+|$)", "", text)
    return (f"[{role}] " + (f"#{number} " if number else "") + text).strip()[:64]


def apply(run_id, label, issue=None, *, task_id=None, dispatch_id=None, role=None):
    try:
        run = command("orchestration", "run-show", "--id", run_id)["run"]
        coordinator = run["coordinator_handle"]
        if not coordinator or run["id"] != run_id:
            raise ValueError("Run의 총괄 터미널을 확인할 수 없습니다.")
        handle = coordinator
        if role:
            if not task_id or not dispatch_id:
                raise ValueError("워커의 Orca Task·Dispatch ID가 필요합니다.")
            dispatch = command("orchestration", "dispatch-show", "--task", task_id)["dispatch"]
            handle = dispatch["assignee_handle"]
            if (not handle or handle == coordinator or dispatch["id"] != dispatch_id or dispatch["task_id"] != task_id
                    or dispatch["run_id"] != run_id or dispatch.get("completed_at") or dispatch.get("capability_revoked_at")
                    or dispatch.get("status") in {"completed", "failed", "stopped", "cancelled", "superseded"}):
                raise ValueError("현재 Run의 유효한 워커 배정을 확인할 수 없습니다.")
        terminals = command("terminal", "list")["terminals"]
        if not isinstance(terminals, list) or not all(isinstance(t, dict) for t in terminals):
            raise ValueError("현재 Orca 버전의 터미널 목록 형식을 확인하세요.")
        terminal = next((t for t in terminals if t.get("handle") == handle and t.get("connected") and not t.get("orphaned")), None)
        if not terminal or not terminal.get("tabId"):
            raise ValueError("연결된 Orca 탭을 확인할 수 없습니다.")
        if any(t.get("tabId") == terminal["tabId"] and t.get("handle") != handle and t.get("connected") for t in terminals):
            raise ValueError("여러 터미널이 탭 하나를 공유합니다. 탭 제목을 유지합니다.")
        name = title(activity.AGENTS.get(role, role) if role else "총괄", label, issue)
        if terminal.get("title") != name:
            command("terminal", "rename", "--terminal", handle, "--title", name)
        return name
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        print(f"Orca 탭 제목 적용 보류 · {exc}", file=sys.stderr)
        return None
