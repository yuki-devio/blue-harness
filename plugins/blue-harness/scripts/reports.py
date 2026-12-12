"""사람이 읽는 단계 산출물을 로컬 HTML로 보관하고 SQLite에는 조회용 참조를 저장한다."""
import hashlib
from html import escape
import json
from pathlib import Path
import re
import tempfile

FIELDS = ("report", "evidence", "comparison", "validation")
LABELS = {"feedback": "관찰·수정 의견", "lessons": "재발 방지 후보", "lesson_checks": "예방 검사 적용 결과",
          "symptom": "문제", "cause": "원인", "prevention": "예방 검사", "note": "관찰 내용", "role": "적용 역할",
          "source": "출처", "outcome": "판정", "observed_evidence": "이번 발생의 근거",
          "summary": "단계 요약", "evidence": "실행 근거", "report": "상세 보고",
          "comparison": "수정 전후 검증", "validation": "화면 검증", "before": "수정 전",
          "after": "현재", "input": "입력·사전 상태", "expected": "기대값", "actual": "관찰값",
          "command": "검사 명령", "environment": "환경", "exit": "종료 코드", "time": "관찰 시각",
          "sha256": "출력 SHA-256", "case": "검사 사례", "revision": "버전", "passed": "기대값 일치"}
DATA = '<script id="blue-data" type="application/json">'


def render(value, *, comparison=False):
    if comparison and isinstance(value, dict) and "before" in value and isinstance(value["before"], dict) and all(
            isinstance(v, dict) and "actual" in v and "expected" in v for v in value["before"].values()):
        rows = []
        for key, old in value["before"].items():
            new = value.get("after", {}).get(key, {})
            rows.append("<tr>" + "".join("<td>" + escape(str(v)) + "</td>" for v in
                (key, old["input"], old["expected"], old["actual"], new.get("actual", "검사 전"),
                 ("통과" if new["passed"] else "실패") if new else "대기")) + "</tr>")
        return ("<table><thead><tr><th>사례</th><th>입력</th><th>기대값</th><th>수정 전</th><th>현재</th>"
                "<th>판정</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table><details>"
                "<summary>실행 명령·환경·버전·출력 지문</summary>" + "".join(render(v) for v in value.values()) + "</details>")
    if isinstance(value, dict):
        return '<dl>' + ''.join('<dt>' + escape(LABELS.get(k, k)) + '</dt><dd>' + render(v) + '</dd>'
                                 for k, v in value.items()) + '</dl>'
    if isinstance(value, list):
        return '<ul>' + ''.join('<li>' + render(v) + '</li>' for v in value) + '</ul>'
    return escape(str(value))


def directory(db):
    path = db.execute("PRAGMA database_list").fetchone()[2]
    return Path(path).parent / "reports"


def file_path(base, digest):
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("보고서 식별자가 올바르지 않습니다.")
    path = base / (digest + ".html")
    if path != path.resolve():
        raise ValueError("보고서 저장 경로를 확인하세요.")
    return path


def load(base, digest):
    raw = file_path(base, digest).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("보고서 무결성 검증에 실패했습니다.")
    html = raw.decode()
    data = html.split(DATA, 1)[1].split("</script>", 1)[0]
    return html, json.loads(data)


def store(db, base, run, step, status, payload):
    from activity import STEPS
    title = STEPS.get(step, step)
    data = json.dumps(payload, ensure_ascii=False).replace("<", r"\u003c")
    html = ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>' + escape(title) + '</title><style>body{font:16px/1.6 system-ui;max-width:72rem;margin:auto;padding:2rem;'
            'color:#202735}table{border-collapse:collapse;width:100%}td,th{border:1px solid #cbd3df;padding:.4rem;text-align:left}dt{font-weight:650}dd,li{margin:0 0 .7rem;white-space:pre-wrap;overflow-wrap:anywhere}'
            'dl{border-left:2px solid #bdc8d8;padding-left:1rem}small{color:#54647b}</style><main><h1>'
            + escape(title) + '</h1><small>' + escape(run + ' · ' + status) + '</small>'
            + ''.join('<section><h2>' + escape(LABELS.get(k, k)) + '</h2>' + render(v, comparison=k == 'comparison') + '</section>' for k, v in payload.items()) + '</main>' + DATA + data + '</script></html>')
    raw = html.encode()
    digest = hashlib.sha256(raw).hexdigest()
    path = file_path(base, digest)
    base.mkdir(parents=True, exist_ok=True)
    if path.exists():
        load(base, digest)
    else:
        with tempfile.NamedTemporaryFile(dir=base, delete=False) as out:
            out.write(raw)
        Path(out.name).replace(path)
    db.execute("INSERT OR IGNORE INTO reports(id,run,step,status) VALUES(?,?,?,?)", (digest, run, step, status))
    return digest


def pack_validation(db, run_id, validation):
    return store(db, directory(db), run_id, "ui-design-review", "검증", {"validation": validation})


def preview_copy(db, run_id, preview):
    if not preview or "validation" not in preview:
        return preview
    copy = dict(preview)
    data = copy.pop("validation")
    copy["validation_document"] = pack_validation(db, run_id, data)
    return copy


def pack(db, run):
    base = directory(db)
    history = []
    for entry in run["history"]:
        row = dict(entry)
        doc = {k: row.pop(k) for k in FIELDS if k in row}
        if set(doc) == {"validation"} and row["step"] == "ui-design-review":
            row["document"] = entry["document"] = pack_validation(db, run["id"], doc["validation"])
        elif doc or (row.get("step") in {"review", "qa", "reproduce", "diagnose"} and row.get("worker")):
            if not row.get("document"):
                row["document"] = entry["document"] = store(db, base, run["id"], row["step"], row["status"],
                                                            {"summary": row.get("summary", ""), **doc})
            row["summary"] = " ".join(row.get("summary", "").split())[:180]
        if row.get("ui_preview"):
            row["ui_preview"] = preview_copy(db, run["id"], row["ui_preview"])
        history.append(row)
    result = dict(run, history=history)
    for key in ("approved_ui", "ui_preview"):
        if result.get(key):
            result[key] = preview_copy(db, run["id"], result[key])
    return result


def unpack(db, run):
    base = directory(db)
    for entry in run["history"]:
        if entry.get("document"):
            entry.update(load(base, entry["document"])[1])
    previews = [run.get("approved_ui"), run.get("ui_preview"), *(h.get("ui_preview") for h in run["history"])]
    for preview in previews:
        if preview and preview.get("validation_document"):
            preview["validation"] = load(base, preview["validation_document"])[1]["validation"]
    return run
