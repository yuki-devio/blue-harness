"""Terminal views over persisted harness events, including older local runs."""
from datetime import datetime, timezone
import json
import sys
import time


def line_for(run_id, source, message):
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return f"[{stamp}] {run_id} {source} | {message}"


def external_event(db, run_id, source, message, stream=None):
    line = line_for(run_id, source, message)
    with db:
        db.execute("INSERT INTO events(run,message) VALUES(?,?)", (run_id, line))
    print(line, file=stream or sys.stdout, flush=True)


def follow(db, run_id=None):
    # An ID replays its history and tails it; without one, start at subscription time.
    cursor = 0 if run_id else db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
    print("Blue Harness 실행 관찰 중 · 종료 Ctrl-C", flush=True)
    try:
        while True:
            sql = "SELECT seq,message FROM events WHERE seq>?"
            args = [cursor]
            if run_id:
                sql += " AND run=?"
                args.append(run_id)
            for cursor, line in db.execute(sql + " ORDER BY seq", args):
                print(line, flush=True)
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
        print("    " + event.replace("\n", "\n    "))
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
