"""Project-scoped, evidence-linked lessons from local runs."""
import hashlib
import json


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
        result.append({k: item[k].strip() for k in fields})
    return result


def save(db, project, run, worker, entries):
    for item in entries:
        key = hashlib.sha256(json.dumps([project, run, worker, item], sort_keys=True).encode()).hexdigest()[:20]
        db.execute("INSERT OR IGNORE INTO lessons VALUES(?,?,?,?,?,?, 'proposed')",
                   (key, project, run, worker, item["symptom"], json.dumps(item, ensure_ascii=False)))


def confirmed(db, project):
    return [dict(id=k, **json.loads(data)) for k, data in db.execute(
        "SELECT id,data FROM lessons WHERE project=? AND status='accepted' ORDER BY rowid DESC LIMIT 20", (project,))]
