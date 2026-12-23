"""현재 배정에 필요한 선행 결과와 원문을 찾을 식별자를 선택한다."""
import json
import re


FIELDS = ("files", "constraints", "checks")
ANALYSIS = {"preflight", "impact", "diagnose", "reproduce", "implementation-design", "implementation-plan", "inspect"}


def selection(data):
    if data is None:
        return {}
    if not isinstance(data, dict) or set(data) - set(FIELDS):
        raise ValueError("handoff에는 files, constraints, checks 배열을 사용하세요.")
    selected = {}
    for key in FIELDS:
        values = data.get(key, [])
        if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
            raise ValueError(f"handoff.{key}에는 비어 있지 않은 문자열 배열이 필요합니다.")
        if values:
            selected[key] = list(dict.fromkeys(v.strip() for v in values))
    return selected


def profile(project, role):
    if role in {"router", "preflight", "specification", "architect", "planner", "policy", "bug-analysis"}:
        return project
    return {k: project[k] for k in ("path", "description", "roles", "technologies", "conventions") if k in project}


def lessons_for_task(lessons, task, prior):
    if len(lessons) <= 3:
        return lessons
    terms = set(re.findall(r"[\w.-]{2,}", (task + " " + json.dumps(
        [entry.get("handoff") for entry in prior if entry.get("handoff")], ensure_ascii=False)).casefold()))
    def relevance(item):
        words = set(re.findall(r"[\w.-]{2,}", " ".join(str(v) for v in item.values()).casefold()))
        return len(terms & words)
    return sorted(lessons, key=relevance, reverse=True)[:3]


def prior(history, step, role):
    # Keep the original entry number across retries and policy detours.
    latest = {}
    for i, entry in enumerate(history, 1):
        phase = entry.get("step")
        status = entry["status"]
        if entry.get("handoff") or phase in ANALYSIS:
            latest[("analysis", phase)] = i
        if status == "user" and entry.get("approved"):
            latest[("approved", i)] = i
        elif status == "user":
            latest[("feedback", phase)] = i
        if phase in {"requirements", "policy", "design", "plan", "acceptance", "options", "policy-handoff", "resume-plan"}:
            latest[("contract", phase)] = i
        if phase == step or status == "incomplete_report":
            latest[("retry", phase, status)] = i
        if role in {"reviewer", "qa"} and phase in {"implement", "review"}:
            latest[("result", phase)] = i
        if role in {"developer", "backend", "frontend", "app", "ui-ux"} and status == "rework":
            latest[("rework", phase)] = i
    if history:
        latest["previous"] = len(history)
    result = []
    for i in sorted(set(latest.values())):
        entry = history[i-1]
        row = dict(entry=i, step=entry.get("step"), status=entry["status"])
        for k in ("summary", "reason", "question", "report", "project_rules", "handoff", "evidence", "graph_analysis", "knowledge_impact"):
            if k not in entry:
                continue
            value = entry[k]
            size = len(value) if isinstance(value, str) else len(json.dumps(value, ensure_ascii=False))
            if size <= 1000:
                row[k] = value
            else:
                if isinstance(value, str):
                    row[k] = value[:550] + "…"
                row.setdefault("read_fields", []).append(k)
        other = [key for key in entry if key not in row and key not in {"summary", "status", "step", "worker", "snapshot", "project", "project_rules", "report", "handoff", "reason", "question", "evidence", "validation"}]
        if other:
            row["available_fields"] = other
        if entry.get("validation", {}).get("findings") and role == "ui-ux":
            row["read_fields"] = [*row.get("read_fields", []), "validation"]
        result.append(row)
    return result
