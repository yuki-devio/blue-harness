"""프로젝트별 피드백과 교훈을 출처에 연결하고 다음 배정의 예방 검사를 고른다."""
import hashlib
import json
import sqlite3
from contextlib import closing

import workspace

import handoff
import reports
import rules


def identity(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


def proposals(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("antipatterns에는 근거가 있는 항목 배열이 필요합니다.")
    result = []
    for item in value:
        fields = ("symptom", "cause", "evidence", "prevention")
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip() for k in fields):
            raise ValueError("안티패턴에는 symptom, cause, evidence, prevention이 필요합니다.")
        row = {k: item[k].strip() for k in fields}
        if "role" in item:
            if item["role"] not in rules.ROLES:
                raise ValueError("교훈의 role은 등록된 에이전트 역할이어야 합니다.")
            row["role"] = item["role"]
        if "feedback_id" in item:
            if not isinstance(item["feedback_id"], str):
                raise ValueError("피드백 ID가 필요합니다.")
            row["feedback_id"] = item["feedback_id"]
        result.append(row)
    return result


def observe(db, project, run, role, source, worker, note):
    note = note.strip()
    if not note:
        raise ValueError("관찰한 문제 또는 수정 의견이 필요합니다.")
    key = identity(project, run, role, source, worker, note)
    db.execute("""INSERT OR IGNORE INTO feedback(id,project,run,role,source,worker,note)
                  VALUES(?,?,?,?,?,?,?)""", (key, project, run, role, source, worker, note))
    return key


def save(db, project, run, worker, entries, role=None):
    for proposal in entries:
        item = dict(proposal)
        feedback = item.pop("feedback_id", None)
        if feedback:
            row = db.execute("SELECT role FROM feedback WHERE project=? AND id=?", (project, feedback)).fetchone()
            if not row:
                raise ValueError("같은 프로젝트에서 확인한 피드백 ID가 필요합니다.")
            item.setdefault("role", row[0])
        if role and "role" not in item:
            item["role"] = role
        # Keep one adoption decision for the same precaution. Record each occurrence's own evidence.
        key = identity(project, item.get("role"), item["symptom"], item["cause"], item["prevention"])
        for old_key, data, old_run, old_worker in db.execute(
                "SELECT id,data,run,worker FROM lessons WHERE project=? AND symptom=?", (project, item["symptom"])):
            old = json.loads(data)
            if old.get("role") == item.get("role") and all(old[k] == item[k] for k in ("cause", "prevention")):
                key = old_key
                if not db.execute("SELECT 1 FROM lesson_occurrences WHERE lesson=? LIMIT 1", (key,)).fetchone():
                    db.execute("INSERT OR IGNORE INTO lesson_occurrences VALUES(?,?,?,?,?)",
                               (key, old_run, old_worker, old["evidence"], ""))
                break
        db.execute("INSERT OR IGNORE INTO lessons VALUES(?,?,?,?,?,?, 'proposed')",
                   (key, project, run, worker, item["symptom"], json.dumps(item, ensure_ascii=False)))
        db.execute("""INSERT OR IGNORE INTO lesson_occurrences(lesson,run,worker,evidence,feedback)
                      VALUES(?,?,?,?,?)""", (key, run, worker, item["evidence"], feedback or ""))


def applies(target, role):
    return not target or target == role or (target == "developer" and role in {"implementer","backend","frontend","app"})


def context(db, project, role, task="", prior=(), run=None):
    lessons = [dict(id=k, **json.loads(data)) for k, data in db.execute(
        "SELECT id,data FROM lessons WHERE project=? AND status='accepted' ORDER BY rowid DESC", (project,))]
    selected = handoff.lessons_for_task([v for v in lessons if applies(v.get("role"), role)], task, prior)
    result = {"verified_antipatterns": selected} if selected else {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='feedback'").fetchone():
        rows = db.execute("""SELECT f.id,f.role,f.note,f.source,f.run FROM feedback f
            WHERE f.project=? AND f.dismissed=0 AND NOT EXISTS
              (SELECT 1 FROM lesson_occurrences o WHERE o.feedback=f.id)
            ORDER BY (f.run=?) DESC, f.rowid DESC""", (project, run or ""))
        observations = []
        for key, target, note, source, origin in rows:
            if applies(target, role):
                observations.append(dict(id=key, source=source, note=note[:420], run=origin))
                if len(observations) == 3:
                    break
        if observations:
            result["feedback_to_check"] = observations
    return result


def existing_context(root, owner, role, task):
    path = workspace.state_dir(root) / "runtime/workflows.sqlite3"
    if not path.is_file() or path.resolve() != path:
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='lessons'").fetchone():
            return {}
        return context(db, owner.relative_to(root).as_posix(), role, task)


def record_checks(db, run, worker, role, context, result):
    checks = result.get("lesson_checks", [])
    allowed = {v["id"] for v in context.get("verified_antipatterns", [])}
    if not isinstance(checks, list):
        raise ValueError("lesson_checks에는 이번 배정에서 실제 확인한 검사만 배열로 기록하세요.")
    for check in checks:
        if (not isinstance(check, dict) or not isinstance(check.get("id"), str) or check["id"] not in allowed
                or check.get("outcome") not in ("checked", "recurred")
                or not isinstance(check.get("evidence"), str) or not check["evidence"].strip()):
            raise ValueError("예방 검사에는 전달된 교훈 ID, checked/recurred, 구체적인 실행 근거가 필요합니다.")
        db.execute("INSERT OR REPLACE INTO lesson_checks VALUES(?,?,?,?,?,?)",
                   (check["id"], run, worker, role, check["outcome"], check["evidence"].strip()))


def observations(db, run):
    return [dict(id=k, project=p, role=r, source=s, worker=w, note=n, dismissed=bool(d)) for k,p,r,s,w,n,d
            in db.execute("SELECT id,project,role,source,worker,note,dismissed FROM feedback WHERE run=? ORDER BY rowid", (run,))]


def retrospective(db, run):
    notes = observations(db, run)
    lessons = [dict(id=k, project=p, **json.loads(data), status=status, worker=w, observed_evidence=e,
                    feedback_id=f) for k,p,data,status,w,e,f in db.execute("""
        SELECT l.id,l.project,l.data,l.status,o.worker,o.evidence,o.feedback FROM lesson_occurrences o
        JOIN lessons l ON l.id=o.lesson WHERE o.run=? ORDER BY o.rowid""", (run,))]
    for key, project, data, status, worker in db.execute("""SELECT id,project,data,status,worker FROM lessons l
            WHERE run=? AND NOT EXISTS(SELECT 1 FROM lesson_occurrences o WHERE o.lesson=l.id)""", (run,)):
        lessons.append(dict(id=key, project=project, **json.loads(data), status=status, worker=worker))
    checks = [dict(id=k, role=r, worker=w, outcome=o, evidence=e, prevention=json.loads(d)["prevention"])
              for k,r,w,o,e,d in db.execute("""SELECT c.lesson,c.role,c.worker,c.outcome,c.evidence,l.data
                  FROM lesson_checks c JOIN lessons l ON l.id=c.lesson WHERE c.run=? ORDER BY c.rowid""", (run,))]
    if not notes and not lessons and not checks:
        return None
    return reports.store(db, reports.directory(db), run, "retrospective", "기록",
                         {"feedback": notes, "lessons": lessons, "lesson_checks": checks})


PROMPT = ("반복 가능한 실수·수정에서 확인한 교훈은 antipatterns 배열에 symptom, cause, evidence, prevention을 담는다. "
          "prevention은 다음 작업자가 수행할 검사로 적는다. 다른 역할에 적용되면 role에 역할 ID를 적는다. "
          "feedback_to_check는 관찰 기록이다. 원인과 해결 결과를 확인한 경우에만 해당 feedback_id를 연결한다. "
          "채택된 검사를 실제 적용했으면 lesson_checks에 전달된 id, outcome(checked 또는 문제가 다시 발견되면 recurred), evidence(검사·관찰값)를 기록한다. "
          "팀 정책, 단순 취향, 비밀값은 교훈으로 일반화하지 않는다.")
