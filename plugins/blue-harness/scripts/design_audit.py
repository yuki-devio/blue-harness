"""Read Git and current team design evidence, recording human decisions in the local DB."""
from datetime import datetime, timezone
import getpass
import hashlib
import json
from pathlib import Path
import subprocess

import ui_policy
import workspace


def git(folder, *args, optional=False):
    result = subprocess.run(["git", "--no-optional-locks", "-C", str(folder), *args], capture_output=True)
    if result.returncode:
        if optional:
            return ""
        raise ValueError(f"시안 점검용 Git 경로·기준 커밋을 확인하세요 ({args[0]}).")
    return result.stdout.decode("utf-8", errors="surrogateescape")


def _default_base(repo, head):
    ref = git(repo, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", optional=True).strip()
    branch = git(repo, "symbolic-ref", "-q", "HEAD", optional=True).strip().replace("refs/heads/", "", 1)
    for name in (ref, "refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master"):
        if not name:
            continue
        tip = git(repo, "rev-parse", "--verify", "-q", name+"^{commit}", optional=True).strip()
        if tip:
            if (not branch and head == tip) or branch == name.replace("refs/remotes/origin/", "", 1).replace("refs/heads/", "", 1):
                return None
            return git(repo, "merge-base", head, tip).strip()
    return None


def _diff(owner, commit, patterns, base=None):
    if not base:
        base = git(owner, "rev-parse", "--verify", "-q", commit+"^1", optional=True).strip()
    command = (["diff", base, commit] if base else ["diff-tree", "--root", "--no-commit-id", "-r", commit])
    tokens = git(owner, *command, "--relative", "--name-status", "--no-renames", "-z", "--", *patterns).split("\0")
    return [dict(change=tokens[i], path=tokens[i+1]) for i in range(0, len(tokens)-1, 2)]


def _patterns(values):
    if not isinstance(values, list) or not values:
        raise ValueError("code에 프로젝트 상대 파일 경로나 Git glob을 지정하세요.")
    for path in values:
        if (not isinstance(path, str) or not path or path.startswith(("/", ":", "-")) or "\\" in path
                or any(part in ("", "..", ".") for part in path.split("/")) or any(ord(c) < 32 for c in path)):
            raise ValueError("code는 프로젝트 내부의 상대 경로나 glob이어야 합니다.")
    return [":(glob)"+p for p in values] + [":(exclude,literal).blue-harness.json"]


def _design(root, owner_repo, name, base, head):
    if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("design에는 워크스페이스 상대 시안 파일 경로가 필요합니다.")
    target = root / name
    if target.resolve() != target or target.is_dir():
        raise ValueError("design에 실제 팀 시안 파일 경로를 지정하세요.")
    parent = next(p for p in target.parents if p.exists())
    repo_name = git(parent, "rev-parse", "--show-toplevel", optional=True).strip()
    exists = target.is_file()
    commit = ""
    tracked = False
    dirty = False
    changed = False
    if repo_name:
        repo = Path(repo_name)
        spec = ":(top,literal)" + target.relative_to(repo).as_posix()
        commit = git(repo, "log", "-1", "--format=%H", "--", spec, optional=True).strip()
        tracked = bool(git(repo, "ls-files", "--", spec))
        dirty = bool(git(repo, "status", "--porcelain", "--untracked-files=all", "--", spec))
        if repo == owner_repo:
            changed = bool(_diff(repo, head, [spec], base))
    state = "missing" if not exists else "untracked" if not tracked else "modified" if dirty else "committed"
    # For uncommitted and non-Git design files the bytes distinguish successive reviews.
    content = ""
    if exists and state != "committed":
        digest = hashlib.sha256()
        with target.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 128), b""):
                digest.update(chunk)
        content = digest.hexdigest()
    return dict(design=name, design_commit=commit, design_state=state, design_content=content,
                design_changed_in_range=changed)


def _scan(root, owner, base=None, latest=False):
    root, owner = Path(root).resolve(), Path(owner).resolve()
    policy = ui_policy.settings(root, owner)
    mappings = policy["mappings"]
    if not isinstance(mappings, list):
        raise ValueError("ui_review.mappings에 화면·코드·시안 경로 배열이 필요합니다.")
    if not mappings:
        return [dict(screen_id=None, decision="unconfigured", needs_review=True, code_paths=[],
                     status="점검 범위 미설정 · ui_review.mappings에서 화면·코드·팀 시안 경로를 연결하세요.")]
    repo = Path(git(owner, "rev-parse", "--show-toplevel").strip())
    head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").strip()
    start = (git(repo, "rev-parse", "--verify", "--end-of-options", base+"^{commit}").strip()
             if base else None if latest else _default_base(repo, head))
    rows, seen = [], set()
    for entry in mappings:
        key = entry.get("screen_id") if isinstance(entry, dict) else None
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("각 mappings 항목에 고유한 screen_id가 필요합니다.")
        seen.add(key)
        patterns = _patterns(entry.get("code"))
        changed = _diff(owner, head, patterns, start) if start else None
        if changed == []:
            continue
        info = git(owner, "log", "-1", "--no-renames", "--format=%H%x00%an%x00%aI", head, "--", *patterns).strip()
        if not info:
            continue
        commit, author, date = info.split("\0")
        if changed is None:
            changed = _diff(owner, commit, patterns)
        source = _design(root, repo, entry.get("design"), start, head if start else commit)
        rows.append(dict(screen_id=key, code_commit=commit, author=author, date=date, code_paths=changed,
                         base=start, head=head, code_globs=entry["code"], shared_review=entry.get("reviewed"), **source))
    if start and policy.get("ui_paths"):
        watched = _diff(owner, head, _patterns(policy["ui_paths"]), start)
        mapped = {v["path"] for row in rows for v in row["code_paths"]}
        missing = [v for v in watched if v["path"] not in mapped]
        if missing:
            rows.append(dict(screen_id=None, decision="unmapped", needs_review=True, code_paths=missing,
                             status="화면 매핑 필요 · 변경된 UI 경로에 대응하는 화면 ID를 등록하세요."))
    return rows


def _evidence(row):
    fields = ("code_globs", "design", "design_commit", "design_state", "design_content")
    return hashlib.sha256(json.dumps([row[k] for k in fields], ensure_ascii=True).encode()).hexdigest()


def audit(root, owner, db, base=None, *, latest=False):
    rows = _scan(root, owner, base, latest)
    project = Path(owner).resolve().relative_to(Path(root).resolve()).as_posix()
    receipts = db and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='design_audit_receipts'").fetchone()
    for row in rows:
        if row.get("decision") in {"unconfigured", "unmapped"}:
            continue
        row["evidence"] = _evidence(row)
        decision = (db.execute("SELECT decision,note,reviewer,at FROM design_audit_receipts "
                               "WHERE project=? AND screen=? AND code_commit=? AND evidence=?",
                               (project,row["screen_id"],row["code_commit"],row["evidence"])).fetchone()
                    if receipts else None)
        shared = row.pop("shared_review")
        row["decision_source"] = "local" if decision else None
        if not decision and isinstance(shared, dict):
            if (shared.get("code_commit") == row["code_commit"] and shared.get("evidence") == row["evidence"]
                    and shared.get("decision") in ("confirmed", "deferred")
                    and all(isinstance(shared.get(k), str) and shared[k].strip() for k in ("note", "reviewer"))):
                decision = (shared["decision"], shared["note"], shared["reviewer"], None)
                row["decision_source"] = "project"
        if decision:
            choice, note, reviewer, stamp = decision
            row.update(decision=choice, needs_review=False, note=note, reviewer=reviewer, decided_at=stamp,
                       status="시안 영향 확인됨" if choice=="confirmed" else "사용자가 보류함")
        else:
            row.update(decision="pending", needs_review=True,
                       status="팀 시안 파일 없음 · 확인 필요" if row["design_state"] == "missing" else
                              "동반 변경 · 검토 필요" if row["design_changed_in_range"] else "시안 영향 확인 필요")
    return rows


def acknowledge(db, root, owner, screen_id, commit, note, decision="confirmed", expected_evidence=None):
    if decision not in ("confirmed", "deferred") or not isinstance(note, str) or not note.strip():
        raise ValueError("확인 또는 보류 결정과 검토 의견이 필요합니다.")
    row = next((r for r in _scan(root, owner, latest=True) if r["screen_id"] == screen_id), None)
    if not row or row.get("code_commit") != commit:
        raise ValueError("현재 화면에 대응하는 최신 코드 커밋을 확인하세요.")
    project = Path(owner).resolve().relative_to(Path(root).resolve()).as_posix()
    evidence = _evidence(row)
    if expected_evidence is not None and expected_evidence != evidence:
        raise ValueError("팀 시안이나 코드 매핑이 바뀌었습니다. 최신 점검 결과를 다시 확인하세요.")
    reviewer = getpass.getuser()
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS design_audit_receipts(
                   project TEXT, screen TEXT, code_commit TEXT, evidence TEXT, decision TEXT, note TEXT,
                   reviewer TEXT, at TEXT, PRIMARY KEY(project,screen,code_commit,evidence))""")
        db.execute("INSERT OR REPLACE INTO design_audit_receipts VALUES(?,?,?,?,?,?,?,?)",
                   (project,screen_id,commit,evidence,decision,note.strip(),reviewer,stamp))
    row.pop("shared_review", None)
    reviewed = dict(code_commit=commit, evidence=evidence, decision=decision, note=note.strip(), reviewer=reviewer)
    return {**row, **reviewed, "reviewed": reviewed, "decision_source": "local", "decided_at": stamp,
            "needs_review": False}


def inspect(root, owner, base=None):
    return audit(root, owner, None, base)
