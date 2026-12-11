"""Project recorded worker lifecycles onto the orchestration monitor."""
import json

import activity
import harness_history
import workers


def lifecycle(state):
    phase = state.partition(" · 배정 ")[0]
    if phase in {"시작", "호출", "오케스트레이터 배정", "Orca 시작", "Orca 진행", "running", "in_progress"}:
        return "running"
    if phase.startswith("대기 · ") or phase in {"Orca 사람 승인 요청", "질문 전달 대기", "사람 승인 요청", "분류 확인 대기", "재작업 확인 필요", "Orca 대기", "waiting", "queued", "pending", "blocked"}:
        return "waiting"
    if phase.startswith(("완료 · ", "업무 분류 → ", "재작업 → ")) or phase in {"종료", "종료 코드 0", "Orca 완료", "Orca 자동 재작업", "completed", "done", "ok"}:
        return "completed"
    if phase.startswith("종료 코드 ") or phase in {"Orca 실패", "failed", "error"}:
        return "failed"
    if phase in {"중단", "interrupted", "cancelled"}:
        return "interrupted"
    return "recorded"


def blue_workers(lines):
    by_id = {}
    for position, line in enumerate(lines):
        header, _, message = line.partition(" | ")
        if not message.startswith(workers.PREFIX):
            continue
        data = json.loads(message[len(workers.PREFIX):])
        key = data["worker"]
        entry = by_id.setdefault(key, dict(id=key, state="recorded", parent="", role="", skill="", runtime="",
                                           kind="", detail="", time=""))
        for field in ("role", "skill", "runtime", "kind"):
            if data.get(field):
                entry[field] = data[field]
        parent = data.get("requested_by") if data.get("policy_phase") else None
        if parent or data.get("routed_by"):
            entry["assigned_by"] = parent or data["routed_by"]
        entry["parent"] = entry.get("assigned_by") or data.get("parent") or entry["parent"]
        state = data["state"]
        stamp = header.partition("]")[0].lstrip("[")
        if data.get("kind") == "cli" and state == "오케스트레이터 배정":
            entry.update(started=stamp, start_position=position, run_id=data.get("parent"),
                         step=data.get("step"), workflow=header.rsplit(" ", 1)[-1])
        elif "started" in entry and lifecycle(state) in {"completed", "waiting", "interrupted", "failed"}:
            entry.update(finished=stamp, finish_position=position)
        if state in {"질문 전달 대기", "사람 승인 요청", "대기 · decision"}:
            entry["transition"] = "question_pending"
        elif state.startswith("재작업 → "):
            entry["transition"] = "auto_rework"
        elif state == "재작업 확인 필요":
            entry["transition"] = "rework_check"
        if state != "도구 호출":
            entry["state"] = lifecycle(state)
            if data.get("kind") == "orca":
                phase = state.partition(" · 배정 ")[0]
                entry.pop("outcome", None)
                if phase in {"Orca 사람 승인 요청", "Orca 자동 재작업"}:
                    entry["outcome"] = "approval_required" if phase == "Orca 사람 승인 요청" else "auto_rework"
        if data.get("detail") or state != "도구 호출":
            entry["detail"] = data.get("detail") or state
        entry["time"] = stamp
    return by_id


def local_workers(history, task):
    by_id = {}
    for row in history.agents("", 0, -1, task):
        key = str(row["id"])
        by_id[key] = dict(id=key, parent="", role=row["role"], skill="", runtime=row["engine"],
                          kind="cli", state=lifecycle(row["state"]), detail=row["objective"],
                          time=harness_history.timestamp(row["ended"] or row["started"]))
    relations = history.select(["tasks", "events"], """SELECT e.detail,e.at FROM events e JOIN tasks t ON t.id=e.task
        JOIN scoped p ON p.id=t.project WHERE t.id=:key AND e.kind='agent relation' ORDER BY e.id""", key=task)
    for record in relations:
        try:
            link = json.loads(record["detail"])
        except (ValueError, TypeError):
            continue
        if not isinstance(link, dict) or not link.get("child"):
            continue
        run = str(link.get("run"))
        if run not in by_id:
            continue
        key = run + "/" + str(link["child"])
        child = by_id.setdefault(key, dict(id=key, parent=run, skill="", role="", kind="native",
                                           runtime=by_id[run]["runtime"], state="recorded", detail=""))
        if link.get("parent"):
            child["parent"] = run + "/" + str(link["parent"])
        if link.get("label"):
            child["role"] = str(link["label"])
        if link.get("state"):
            child["state"] = lifecycle(str(link["state"]))
        child["time"] = harness_history.timestamp(record["at"])
    for worker in by_id.values():
        if worker["kind"] == "native" and worker["parent"] not in by_id:
            worker["parent"] = worker["id"].split("/", 1)[0]
    return by_id


def hierarchy(by_id):
    """Build the edges after collecting events, including children reported ahead of parents."""
    children = {}
    for key, worker in by_id.items():
        parent = worker["parent"]
        previous = {key}
        ancestor = parent
        while ancestor in by_id:
            if ancestor in previous:
                parent = ""
                break
            previous.add(ancestor)
            ancestor = by_id[ancestor]["parent"]
        children.setdefault(parent if parent in by_id else "", []).append(key)
    return children
