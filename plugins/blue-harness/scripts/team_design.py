"""Track team-document follow-up separately from the feature and its approved UI."""
import json
from pathlib import Path
from uuid import uuid4

import design_master
import ui_review
import workspace


def save(db, run_id, revision, status, data):
    with db:
        db.execute("INSERT INTO team_design_events(run,revision,status,data) VALUES(?,?,?,?)",
                   (run_id, revision, status, json.dumps(dict(data, recorded=design_master.now()), ensure_ascii=False)))


def inbox(db, run_id=None):
    sql = """SELECT e.run,e.revision,e.status,e.data FROM team_design_events e
             JOIN (SELECT max(seq) seq FROM team_design_events GROUP BY run,revision) t ON t.seq=e.seq"""
    rows = db.execute(sql+(" WHERE e.run=?" if run_id else "")+" ORDER BY e.seq DESC", (run_id,) if run_id else ())
    return [dict(run=r, revision=v, status=s, **json.loads(d)) for r,v,s,d in rows]


def latest(db, run_id, revision):
    return next((e for e in inbox(db, run_id) if e["revision"] == revision), None)


def current_revision(db, run_id):
    row = db.execute("""SELECT revision FROM ui_reviews WHERE run=?
                     AND status IN ('승인', '구현 전후 검증') ORDER BY rowid DESC LIMIT 1""", (run_id,)).fetchone()
    return row[0] if row else None


def stage(root, db, run_id, revision, targets, mapped=()):
    row = db.execute("SELECT path FROM ui_reviews WHERE run=? AND revision=? AND status IN ('승인','구현 전후 검증')", (run_id,revision)).fetchone()
    if not row:
        raise ValueError("해당 실행에서 승인한 시안 또는 검증된 구현 전후 비교서를 지정하세요.")
    archive = workspace.state_dir(root)/"runtime/ui-reviews"
    board = ui_review.local_file(archive, row[0])
    review = dict(path=str(board), revision=revision)
    ui_review.verify_board(review)
    names = set(ui_review.design_candidates(root)).union(mapped)
    # The approved manifest may name a team file outside conventional design folders.
    for (data,) in db.execute("SELECT data FROM team_design_events WHERE run=? AND revision=? AND status='공유 여부 확인'",
                              (run_id, revision)):
        names.update(json.loads(data).get("targets", {}))
    if not targets or any(name not in names for name in targets):
        raise ValueError("확인된 기존 팀 시안 경로를 지정하세요. 다른 위치는 프로젝트 시안 문서로 등록하세요.")
    review["design_targets"] = {n:ui_review.digest(ui_review.local_file(root,n).read_bytes()) for n in targets}
    folder = archive/"team-staging"/uuid4().hex
    if folder.resolve() != folder:
        raise ValueError("팀 시안 준비 경로를 확인하세요.")
    folder.mkdir(parents=True)
    ui_review.stage_targets(root, review, folder)
    data = dict(review=review, directory=str(folder))
    save(db, run_id, revision, "제안 작성 중", data)
    return data


def propose(db, root, run_id, review, folder, hashes):
    import design_proposal
    proposal = design_proposal.build(root, run_id, review, folder, hashes)
    data = dict(review={k:review[k] for k in ("path", "revision", "design_targets")}, proposal=proposal)
    status = "수동 검토 필요" if proposal["manual_only"] else "팀 원본 검토 대기"
    if all(pair["before"] == pair["after"] for pair in proposal["targets"].values()):
        status = "원본과 일치"
    data["status_label"] = status
    save(db, run_id, review["revision"], status, data)
    return data
