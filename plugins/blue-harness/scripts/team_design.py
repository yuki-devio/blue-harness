"""Track team-document follow-up separately from the feature and its approved UI."""
import json
import getpass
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
    entries = [dict(run=r, revision=v, status=s, **json.loads(d)) for r,v,s,d in rows]
    if any(e["status"] in {"선행 시안 대기","일부 선행 시안 대기"} for e in entries):
        import design_followups
        states = {}
        for item in design_followups.rows(db, include_done=True):
            states.setdefault((item["run"],item["revision"]), set()).add(item["status"])
        for entry in entries:
            observed = states.get((entry["run"],entry["revision"]), set())
            if entry["status"] == "선행 시안 대기" and len(observed) == 1:
                entry["status"] = next(iter(observed))
    return entries


def latest(db, run_id, revision):
    return next((e for e in inbox(db, run_id) if e["revision"] == revision), None)


def has_anchor(root, name, anchor):
    if not anchor or not (root / name).is_file():
        return False
    path = ui_review.local_file(root, name)
    if path.stat().st_size > 64 * 1024 * 1024:
        return False
    return match_anchor(name, anchor, path.read_bytes())


def match_anchor(name, anchor, data):
    path = Path(name)
    if not anchor or path.suffix.lower() not in {".md", ".mdx", ".html", ".htm", ".svg", ".json", ".txt", ".pen", ".drawio"}:
        return False
    try:
        text = data.decode("utf-8")
        if path.suffix.lower() != ".pen":
            return text.count(anchor) == 1
        # Pen node IDs survive style changes. A reference to an ID is not the node itself.
        pending = list(json.loads(text)["children"])
        while pending:
            node = pending.pop()
            if node.get("id") == anchor:
                return True
            pending.extend(node.get("children", []))
    except (UnicodeError, ValueError, KeyError, TypeError, AttributeError):
        return False
    return False


def scope(root, targets, spec, fallback):
    if not isinstance(spec, dict):
        spec = {}
    result = {}
    for name in targets:
        entry = spec.get(name, {})
        if not isinstance(entry, dict):
            entry = {}
        def field(key):
            value = entry.get(key)
            return value.strip() if isinstance(value, str) else ""
        anchor = field("anchor")
        present = has_anchor(root, name, anchor)
        result[name] = dict(anchor=anchor, baseline=targets[name], change=field("change") or fallback,
                            prerequisite=field("prerequisite") or "팀 시안에서 변경 대상 요소 확인",
                            prior_issue=field("prior_issue"), present=present)
    return result


def record_scope(root, db, run_id, revision, targets, requirement, issue, *, visual=False):
    missing = [name for name, item in requirement.items() if not item["present"]]
    if missing:
        status = "선행 시안 대기" if len(missing) == len(requirement) else "일부 선행 시안 대기"
    else:
        status = "팀 시안 영향 확인" if visual else "공유 여부 확인"
    import design_followups
    with db:
        for name in missing:
            design_followups.register(db, run_id, revision, name, requirement[name], issue)
        save(db, run_id, revision, status, dict(targets=targets, design_scope=requirement, issue=issue))
    if missing:
        update_reader(root)


def update_reader(root):
    # Existing daily links already authorize the installed reader. Refresh its code on plugin upgrade.
    base = workspace.state_dir(root)/"runtime/design-master"
    index = base/"index.json"
    if (index.is_file() and any(s.get("daily") for s in workspace.read_object(index).get("sources", {}).values())
            and not (base/"reader/scripts/design_followups.py").is_file()):
        import design_schedule
        design_schedule.prepare(root)


def saved_scope(db, run_id, revision):
    for (data,) in db.execute("SELECT data FROM team_design_events WHERE run=? AND revision=? ORDER BY seq DESC",
                              (run_id, revision)):
        entry = json.loads(data)
        if "design_scope" in entry:
            return entry["design_scope"]
    return {}


def current_revision(db, run_id):
    row = db.execute("""SELECT revision FROM ui_reviews WHERE run=?
                     AND status IN ('승인', '구현 전후 검증') ORDER BY rowid DESC LIMIT 1""", (run_id,)).fetchone()
    return row[0] if row else None


def stage(root, db, run_id, revision, targets, mapped=(), *, include_prior=None, confirmed=None):
    row = db.execute("SELECT path FROM ui_reviews WHERE run=? AND revision=? AND status IN ('승인','구현 전후 검증')", (run_id,revision)).fetchone()
    if not row:
        raise ValueError("해당 실행에서 승인한 시안 또는 검증된 구현 전후 비교서를 지정하세요.")
    archive = workspace.state_dir(root)/"runtime/ui-reviews"
    board = ui_review.local_file(archive, row[0])
    review = dict(path=str(board), revision=revision)
    ui_review.verify_board(review)
    requirements = saved_scope(db, run_id, revision)
    import design_followups
    for row in design_followups.rows(db):
        if (row["run"], row["revision"]) == (run_id, revision) and row["target"] in requirements:
            requirements[row["target"]]["anchor"] = row["anchor"]
    names = set(ui_review.design_candidates(root)).union(mapped, requirements)
    if include_prior and confirmed:
        raise ValueError("선행 변경을 포함하거나 기존 요소를 확인하는 방법 중 하나를 지정하세요.")
    if (include_prior is not None and not include_prior.strip()) or (confirmed is not None and not confirmed.strip()):
        raise ValueError("담당 범위 또는 확인한 요소와 근거를 적으세요.")
    # The approved manifest may name a team file outside conventional design folders.
    for (data,) in db.execute("SELECT data FROM team_design_events WHERE run=? AND revision=? AND status='공유 여부 확인'",
                              (run_id, revision)):
        names.update(json.loads(data).get("targets", {}))
    if not targets or any(name not in names for name in targets):
        raise ValueError("확인된 기존 팀 시안 경로를 지정하세요. 다른 위치는 프로젝트 시안 문서로 등록하세요.")
    review["design_targets"] = {n:ui_review.digest(ui_review.local_file(root,n).read_bytes()) for n in targets}
    notes = {}
    for name in targets:
        entry = requirements.get(name)
        if not entry:
            continue
        present = has_anchor(root, name, entry["anchor"])
        if present:
            notes[name] = "이번 변경만 · " + entry["change"]
        elif include_prior:
            notes[name] = (f"선행 변경까지 포함 · {entry['prerequisite']} / 이번 변경 · {entry['change']} / "
                           f"담당 요청 · {include_prior} ({getpass.getuser()})")
        elif confirmed and not entry["anchor"]:
            notes[name] = f"팀 원본에서 현재 요소를 직접 확인 · {confirmed} / 이번 변경 · {entry['change']}"
        else:
            raise ValueError(f"선행 시안 대기 · {name} · {entry['prerequisite']} / 내 변경 · {entry['change']}. "
                             "대상 요소가 반영된 뒤 다시 준비하세요. 선행 변경까지 맡기로 결정하면 --include-prerequisite에 범위를 적으세요.")
    if notes:
        review["scope_notes"] = notes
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
