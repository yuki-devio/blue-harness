"""대조 사례를 실제 실행기의 도구 결과와 연결한다. 원시 출력은 디스크에 복제하지 않는다."""
from datetime import datetime, timezone
import hashlib
import json
import shlex


def command_text(raw):
    try:
        parts = shlex.split(raw)
    except ValueError:
        return raw.strip()
    if len(parts) == 3 and parts[1] in {"-c", "-lc"}:
        return parts[2]
    return raw.strip()


def decode(runtime, raw):
    commands, pending, message = [], {}, ""
    for line in raw.decode().splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError("실행기의 JSON 이벤트 형식을 확인하세요.")
        if runtime == "codex" and event.get("type") == "item.completed":
            item = event["item"]
            if item["type"] == "agent_message":
                message = item["text"]
            if item["type"] == "command_execution" and type(item.get("exit_code")) is int:
                commands.append((command_text(item["command"]), item["aggregated_output"], item["exit_code"]))
        elif runtime == "claude":
            blocks = event["message"].get("content", []) if isinstance(event.get("message"), dict) else []
            for item in blocks:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "tool_use" and item.get("name") == "Bash":
                    pending[item["id"]] = item["input"]["command"]
                if item.get("type") == "tool_result" and item.get("tool_use_id") in pending:
                    out = item.get("content", "")
                    if isinstance(out, list):
                        out = "\n".join(b["text"] for b in out if b.get("type") == "text")
                    # Claude reports a tool error flag, not necessarily a numeric exit code.
                    commands.append((command_text(pending.pop(item["tool_use_id"])), out,
                                     "tool_error" if item.get("is_error") else "tool_ok"))
            if event.get("type") == "result":
                message = event.get("result", "")
    return message.encode(), commands


PROMPT = """검사 결과 comparisons 배열에 사례별 case(고정 ID), input(같은 입력/픽스처), environment(조건),
expected(기대 출력 한 줄), actual(직접 실행한 검사 출력에서 관찰값 한 줄), command(실행한 명령)을 담는다.
현재 CLI에서 프로젝트 테스트나 읽기 전용 진단 명령을 직접 실행한다. 실제 처리 경로를 거친 출력에서
민감정보 없는 관찰값 한 줄을 그대로 선택한다. echo로 기대값을 만들거나 저장된 결론을 출력하지 않는다.
전후에 같은 검사 명령·입력·환경·기대값을 사용한다. 코드 버전은 해당 워크트리에서 git rev-parse HEAD 또는 프로젝트 버전 검사를 실행한 출력 한 줄을 revision에 명시한다.
과거 버전 확인이 필요하면 격리된 체크아웃에서 같은 검사를 실행한다. 필수 데이터가 없으면 blocked다."""


def compare(rows, commands, revision, before=None, defect=False, distinct_versions=False):
    if not isinstance(rows, list) or not rows:
        raise ValueError("실제 검사에서 얻은 comparisons 사례가 필요합니다.")
    checked = {}
    for row in rows:
        fields = ("case", "input", "environment", "expected", "actual", "command")
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip() for k in fields):
            raise ValueError("재현 입력·환경·기대값·관찰값·실행 명령이 필요합니다.")
        item = {k: row[k].strip() for k in fields}
        key = item["case"]
        if key in checked:
            raise ValueError("검증 사례 ID가 중복됩니다.")
        match = next(((out, code) for command, out, code in reversed(commands)
                      if command == item["command"] and item["actual"] in [s.strip() for s in out.splitlines()]), None)
        if not match:
            raise ValueError("현재 워커의 실제 명령 출력에서 관찰값을 확인할 수 없습니다.")
        out, code = match
        reported = row.get("revision")
        if reported and (not isinstance(reported, str) or not any(reported in out.splitlines() for _, out, _ in commands)):
            raise ValueError("보고한 버전을 현재 실행 기록에서 확인할 수 없습니다.")
        item.update(exit=code, revision=reported or revision,
                    time=datetime.now(timezone.utc).isoformat(), sha256=hashlib.sha256(out.encode()).hexdigest(),
                    passed=item["actual"] == item["expected"] and code in (0, "tool_ok"))
        checked[key] = item
    if before is None:
        if defect and all(v["actual"] == v["expected"] for v in checked.values()):
            raise ValueError("수정 전 실패가 재현되지 않았습니다.")
        return {"before": checked}
    if before.keys() != checked.keys() or any(before[k][f] != row[f] for k, row in checked.items()
            for f in ("input", "environment", "expected", "command")):
        raise ValueError("수정 전과 동일한 사례·입력·환경·기대값·명령으로 다시 검사하세요.")
    if distinct_versions and any(before[k]["revision"] == v["revision"] for k, v in checked.items()):
        raise ValueError("서로 다른 과거·현재 버전에서 실행했는지 확인할 수 없습니다. 각 버전의 근거를 수집하세요.")
    return {"before": before, "after": checked}
