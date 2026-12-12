"""Keep a developer's outstanding design change open independently of the implementation run."""
import getpass
import json
import os
from pathlib import Path
import sqlite3
import subprocess

import design_master
import team_design
import ui_policy
import ui_review
import ui_source
import workspace


def register(db, run, revision, target, item, issue):
    db.execute("""INSERT OR IGNORE INTO design_followups(run,revision,target,issue,scope)
                  VALUES(?,?,?,?,?)""", (run, revision, target, issue or "", json.dumps(item, ensure_ascii=False)))


def rows(db, include_done=False):
    if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='design_followups'").fetchone():
        return []
    query = "SELECT run,revision,target,issue,scope,observation,closed FROM design_followups "
    if not include_done:
        query += "WHERE closed IS NULL "
    result = []
    for run, rev, target, issue, scope, observation, closed in db.execute(query + "ORDER BY rowid DESC"):
        item = json.loads(scope)
        observed = json.loads(observation or "{}")
        status = "팀 시안 반영 확인" if closed else observed.get("status", "선행 시안 대기")
        result.append(dict(run=run, revision=rev, target=target, issue=issue, **item,
                           observed=observed, status=status, receipt=json.loads(closed) if closed else None))
    return result


def _git(folder, *args):
    r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, timeout=15)
    return r.stdout if r.returncode == 0 else b""


def _source(root, target, tips):
    file = root / target
    if file.resolve() != file or root not in file.parents:
        raise ValueError("팀 시안 경로가 변경되었습니다.")
    folder = next(p for p in file.parents if p.is_dir())
    top = _git(folder, "rev-parse", "--show-toplevel").strip()
    if top:
        repo = Path(os.fsdecode(top))
        index = workspace.state_dir(root)/"runtime/design-master/index.json"
        config = ui_policy.settings(root, repo if root in repo.parents else root)
        if index.is_file():
            links = [s for s in workspace.read_object(index).get("sources", {}).values()
                     if Path(s["path"]) == file or Path(s["path"]) in file.parents]
            if links:
                link = max(links, key=lambda s: len(Path(s["path"]).parts))
                if link.get("remote") and link.get("branch", "").startswith("refs/heads/"):
                    config.update(source_remote=link["remote"], source_branch=link["branch"][11:])
        remotes = _git(repo, "remote").decode().splitlines()
        if remotes:
            key = (repo, config.get("source_remote"), config.get("source_branch"))
            if key not in tips:
                try:
                    tips[key] = ui_source._upstream(repo, config, remotes)
                except ValueError as exc:
                    tips[key] = exc
            if isinstance(tips[key], ValueError):
                raise tips[key]
            name, commit = tips[key]
            spec = commit + ":" + file.relative_to(repo).as_posix()
            size = _git(repo, "cat-file", "-s", spec).strip()
            if not size:
                return b"", name + " " + commit, True
            if int(size) > 64 * 1024 * 1024:
                raise ValueError("검토할 팀 시안이 64 MiB를 초과합니다.")
            return _git(repo, "cat-file", "blob", spec), name + " " + commit, True
    if not file.exists():
        return b"", "로컬 팀 시안", False
    if file.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("검토할 팀 시안이 64 MiB를 초과합니다.")
    return file.read_bytes(), "로컬 팀 시안", False


def _reviewed(db, row):
    entries = db.execute("""SELECT data FROM team_design_events WHERE run=? AND revision=?
                         AND status IN ('로컬 원본 반영','팀 PR 인계 대기') ORDER BY seq DESC""", (row["run"], row["revision"]))
    for (data,) in entries:
        item = json.loads(data)
        proposal = item.get("proposal", {})
        pair = proposal.get("targets", {}).get(row["target"], {})
        if pair and pair["before"] != pair["after"]:
            return dict(sha256=pair["after"], proposal=proposal["digest"], reviewer=item["reviewer"], note=item["note"])
    return {}


def refresh(root, db):
    tips, cache = {}, {}
    for row in rows(db):
        target = row["target"]
        if target not in cache:
            try:
                cache[target] = _source(root, target, tips)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                cache[target] = str(exc)
        source = cache[target]
        if isinstance(source, str):
            info = dict(status="팀 원본 조회 대기", reason=source)
        else:
            data, origin, remote = source
            sha = ui_review.digest(data) if data else ""
            ready = data and team_design.match_anchor(target, row["anchor"], data)
            status = "내 변경 반영 가능" if ready else "선행 시안 대기"
            if not row["anchor"] and sha and sha != row.get("baseline"):
                status = "원본 변경 · 대상 확인 필요"
            info = dict(status=status, sha256=sha, source=origin, remote=remote)
        receipt = None
        reviewed = _reviewed(db, row)
        if info.get("remote") and reviewed and reviewed["sha256"] == info.get("sha256"):
            receipt = dict(reviewed, source=info["source"], at=design_master.now())
        with db:
            if receipt:
                db.execute("UPDATE design_followups SET closed=? WHERE run=? AND revision=? AND target=? AND closed IS NULL",
                           (json.dumps(receipt, ensure_ascii=False), row["run"], row["revision"], target))
            db.execute("UPDATE design_followups SET observation=? WHERE run=? AND revision=? AND target=? AND closed IS NULL",
                       (json.dumps(dict(info, checked=design_master.now()), ensure_ascii=False),
                        row["run"], row["revision"], target))
    return rows(db)


def finish(root, db, run, revision, target, sha, note):
    refresh(root, db)
    row = next((r for r in rows(db, include_done=True) if (r["run"],r["revision"],r["target"]) == (run,revision,target)), None)
    if row and row["receipt"]:
        return row["receipt"]
    if not row or not note.strip() or not sha or sha != row["observed"].get("sha256"):
        raise ValueError("열린 후속 작업과 직접 확인한 최신 팀 시안 SHA-256, 반영 근거가 필요합니다.")
    reviewed = _reviewed(db, row)
    if reviewed.get("sha256") != sha:
        raise ValueError("선행 요소 등록만으로 닫을 수 없습니다. 내 변경을 검토한 제안과 팀 원본이 일치해야 합니다.")
    receipt = dict(sha256=sha, note=note.strip(), reviewer=getpass.getuser(), at=design_master.now(),
                   source=row["observed"]["source"])
    with db:
        db.execute("UPDATE design_followups SET closed=? WHERE run=? AND revision=? AND target=? AND closed IS NULL",
                   (json.dumps(receipt,ensure_ascii=False), run,revision,target))
    return receipt


def locate(root, db, run, revision, target, anchor):
    row = next((r for r in rows(db) if (r["run"],r["revision"],r["target"]) == (run,revision,target)), None)
    data, _, _ = _source(root, target, {})
    if not row or not team_design.match_anchor(target, anchor, data):
        raise ValueError("열린 후속 작업과 최신 팀 시안에 실제로 있는 요소 식별자가 필요합니다.")
    with db:
        stored = db.execute("SELECT scope FROM design_followups WHERE run=? AND revision=? AND target=?",
                            (run, revision, target)).fetchone()
        item = dict(json.loads(stored[0]), anchor=anchor)
        db.execute("UPDATE design_followups SET scope=? WHERE run=? AND revision=? AND target=? AND closed IS NULL",
                   (json.dumps(item, ensure_ascii=False), run, revision, target))
    return next(r for r in refresh(root, db) if (r["run"],r["revision"],r["target"]) == (run,revision,target))


def daily(root):
    path = workspace.state_dir(root)/"runtime/workflows.sqlite3"
    if path.is_file() and path.resolve() == path:
        from contextlib import closing
        with closing(sqlite3.connect(path, timeout=10)) as db:
            refresh(root, db)
