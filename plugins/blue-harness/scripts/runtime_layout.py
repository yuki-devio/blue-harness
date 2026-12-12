"""워크플로우 잠금과 이전 이슈 자료를 작업별로 배치한다."""
from contextlib import contextmanager, nullcontext
import fcntl
import hashlib
import os
from pathlib import Path
import re
import sqlite3

import activity
import task_folders
import workspace

LOCK = re.compile(r"[0-9a-f]{64}\.lock")
ISSUE = re.compile(r"issue-([1-9][0-9]*)(?:[-_.].+)?", re.I)


def local(path):
    if path.resolve() != path:
        raise ValueError(f"심볼릭 링크 경로를 확인하세요: {path}")
    return path


def legacy_locks(runtime):
    return sorted(p for p in runtime.iterdir() if LOCK.fullmatch(p.name))


def lock_path(runtime, key):
    name = hashlib.sha256(key.encode()).hexdigest() + ".lock"
    legacy = runtime / name
    target = runtime / "locks" / name
    # All clients in a pre-upgrade workspace keep using the old namespace until offline migration.
    if legacy.exists() or (not target.exists() and runtime.exists() and legacy_locks(runtime)):
        return local(legacy)
    return local(target)


@contextmanager
def layout_guard(runtime, exclusive=False):
    folder = local(runtime / "locks")
    folder.mkdir(exist_ok=True)
    with local(folder / ".layout").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


def busy(path):
    with local(path).open("rb") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def has_table(db, name):
    return db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def index_ids(db):
    selects = [f"SELECT {field} FROM {table}" for table, field in (("runs", "id"), ("events", "run"))
               if has_table(db, table)]
    return [row[0] for row in db.execute(" UNION ".join(selects))] if selects else []


def references(runtime, db, names):
    # Look up original paths in durable harness data. Arbitrary external scripts cannot be indexed.
    if not names:
        return set()
    pattern = re.compile(rb'(?:^|[^\w.-])(' + b'|'.join(re.escape(os.fsencode(n)) for n in sorted(names, key=len, reverse=True))
                         + rb')(?=$|[^\w.-])')
    found = set()
    def scan(data):
        found.update(os.fsdecode(match[1]) for match in pattern.finditer(data))
    if db:
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        for (table,) in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            for row in db.execute("SELECT * FROM " + quoted):
                for field in row:
                    if isinstance(field, str):
                        scan(field.encode())
    durable = [local(runtime / folder) for folder in ("reports", "journals", "ui-reviews", "design-master",
                                                       "design-proposals", "tasks", "parallel")]
    legacy = [runtime / name for name in names]
    for path in runtime.iterdir():
        if path.is_symlink():
            scan(os.fsencode(os.readlink(path)))
    for base in durable + legacy:
        paths = base.rglob("*") if base.is_dir() else [base]
        for path in paths:
            if path.is_symlink():
                if runtime / "tasks/by-issue" not in path.parents:
                    scan(os.fsencode(os.readlink(path)))
                continue
            if not path.is_file() or path.suffix.lower() not in {
                    ".md", ".log", ".json", ".html", ".txt", ".js", ".mjs", ".cjs", ".ts",
                    ".sh", ".zsh", ".bash", ".py", ".yaml", ".yml", ".csv", ".xml", ".css", ".toml"}:
                continue
            with path.open("rb") as stream:
                tail = b""
                while chunk := stream.read(65536):
                    scan(tail + chunk)
                    tail = chunk[-512:]
    return found


def organize(root, apply=False, offline=False):
    runtime = local(workspace.state_dir(root) / "runtime")
    report = {"mode": "apply" if apply else "preview", "offline": offline, "entries": [], "indices": [], "warnings": []}
    if not runtime.exists():
        return report
    database = local(runtime / "workflows.sqlite3")
    if database.exists() and apply:
        import workflow
        db = workflow.database(root)
    else:
        db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) if database.exists() else None
    try:
        with layout_guard(runtime, exclusive=True) if apply else nullcontext():
            _organize(runtime, db, apply, offline, report)
        for run_id in index_ids(db):
            try:
                folder = local(task_folders.directory(runtime, run_id))
                if local(folder / "README.md").exists():
                    continue
                if apply:
                    activity.save_document(db, root, run_id)
                    if not (folder / "README.md").is_file():
                        raise ValueError("작업을 색인할 기록이 없습니다.")
                report["indices"].append(run_id)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
                report["warnings"].append(f"{run_id} · {error}")
        return report
    finally:
        if db:
            db.close()


def _organize(runtime, db, apply, offline, report):
    old = legacy_locks(runtime)
    files = sorted(p for p in runtime.iterdir() if ISSUE.fullmatch(p.name) and not p.is_symlink()
                   and (p.is_dir() or p.is_file()))
    held = []
    if offline:
        for guard in [*old, *(runtime / "locks").glob("*.lock")]:
            if guard.is_symlink() or not guard.is_file() or busy(guard):
                held.append(guard.name)
    if held:
        report["warnings"].append("사용 중이거나 확인할 수 없는 잠금이 있어 이동을 보류합니다: " + ", ".join(held))
    # Add old issue names to the durable index first. Repeated invocations can upgrade these links to a move.
    active = set()
    if has_table(db, "runs") and has_table(db, "run_issues"):
        active = {row[0] for row in db.execute("""
            SELECT DISTINCT i.number FROM run_issues i JOIN runs r ON r.id=i.run
            WHERE json_extract(r.data,'$.state') NOT IN ('completed','cancelled')""")}
    refs = references(runtime, db, [p.name for p in files]) if offline and not held else set()
    for src in files:
        number = ISSUE.fullmatch(src.name)[1]
        dest = local(runtime / "tasks" / "by-issue" / ("issue-" + number) / "artifacts") / src.name
        ours = dest.is_symlink() and os.readlink(dest) == os.path.relpath(src, dest.parent)
        reason = ""
        conflict = os.path.lexists(dest) and not ours
        if conflict:
            reason = "이미 다른 자료가 있는 대상"
        elif held or int(number) in active or src.name in refs:
            reason = "실행 중이거나 기존 경로를 참조하는 자료"
        elif offline and (src.suffix.lower() in {".js", ".mjs", ".cjs", ".py", ".sh"}
                          or src.is_dir() and any(p.is_symlink() for p in src.rglob("*"))):
            reason = "상대 경로에 의존할 수 있는 스크립트 또는 링크 포함 폴더"
        move = offline and not reason
        action = "move" if move else "link"
        if conflict:
            action = "skip"
        elif ours and not move:
            action = "linked"
        report["entries"].append({"source": src.name, "target": str(dest.relative_to(runtime)),
                                  "action": action, "reason": reason})
        if not apply or conflict:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if move:
            if ours:
                dest.unlink()
            try:
                src.rename(dest)
            except OSError:
                if ours:
                    dest.symlink_to(os.path.relpath(src, dest.parent))
                raise
        elif not ours:
            dest.symlink_to(os.path.relpath(src, dest.parent), target_is_directory=src.is_dir())
    for src in old:
        dest = local(runtime / "locks") / src.name
        move = offline and not held and src.is_file() and not src.is_symlink() and not os.path.lexists(dest)
        report["entries"].append({"source": src.name, "target": str(dest.relative_to(runtime)),
                                  "action": "move" if move else "keep"})
        if move and apply:
            src.rename(dest)
