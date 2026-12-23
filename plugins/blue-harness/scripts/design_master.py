"""Build the private Pen canvas from approved comparisons and linked design sources."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

import workspace

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
PLATFORMS = {"desktop-web": "PC 웹", "mobile-web": "모바일 웹", "app": "앱", "source": "팀 원본"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    if path.is_symlink():
        raise ValueError(f"로컬 시안 파일 경로를 확인하세요: {path.name}")
    if path.exists() and path.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(path)


def directory(root):
    workspace.prepare_local_state(root)
    base = workspace.runtime_dir(root) / "design-master"
    if base.resolve() != base:
        raise ValueError("로컬 전체 시안 폴더의 경로를 확인하세요.")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    assets = base / "assets"
    if assets.is_symlink():
        raise ValueError("시안 자산 폴더의 경로를 확인하세요.")
    assets.mkdir(exist_ok=True)
    return base


@contextmanager
def locked(root):
    base = directory(root)
    fd = os.open(base / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        pen = base / "service.pen"
        if pen.is_symlink():
            raise ValueError("서비스 시안 경로를 확인하세요.")
        if not pen.exists():
            write(pen, (TEMPLATES / "service.pen").read_bytes())
        path = base / "index.json"
        index = workspace.read_object(path) if path.exists() else dict(screens={}, sources={}, approvals={})
        yield base, index
        save(base, index)


def version(index, key, label, states, provenance, *, merge):
    screen = index["screens"].setdefault(key, dict(label=label, history=[]))
    prior = screen["history"][-1]["states"] if screen["history"] else {}
    screen["label"] = label
    current = dict(prior) if merge else {}
    current.update({s["platform"] + "/" + s["logical_state"]: s for s in states})
    if current == prior:
        return
    screen["history"].append(dict(version=len(screen["history"]) + 1, states=current, **provenance))


def canvas(index):
    nodes = []
    def label(content, x, y, size=16, color="#272d3d"):
        nodes.append(dict(type="text", name=str(content)[:100], content=str(content), x=x, y=y,
                          fontFamily="Inter", fontSize=size, fill=color))
    y = 20
    if not index["screens"]:
        label("승인된 화면 또는 연결한 팀 시안이 여기에 표시됩니다.", 0, y)
    for key, screen in sorted(index["screens"].items()):
        item = screen["history"][-1]
        label(f'{screen["label"]}   ·   v{item["version"]}', 0, y, 28)
        label(f'{key}   ·   {item["author"]}   ·   {item["date"]}   ·   {item.get("issue") or item["source"]}', 0, y+40)
        y += 72
        if len(screen["history"]) > 1:
            previous = screen["history"][-2]
            label(f'이전 v{previous["version"]}   ·   {previous["author"]}   ·   {previous["date"]}', 0, y, 15)
            y += 28
        y += 12
        if not item["states"]:
            label("원본에서 삭제됨", 0, y)
            y += 64
            continue
        columns = [p for p in PLATFORMS if any(s["platform"] == p for s in item["states"].values())]
        logical_states = dict.fromkeys(s["logical_state"] for s in item["states"].values())
        for logical in logical_states:
            row_height = 0
            for col, platform in enumerate(columns):
                state = item["states"].get(platform + "/" + logical)
                if not state:
                    continue
                x = col * 760
                label(f'{PLATFORMS[platform]}   ·   {state["title"]}', x, y, 19)
                label(logical + "   ·   " + state["id"] + ("   ·   제안 전용" if state["status"] == "proposal" else ""), x, y+28)
                w, h = state["width"], state["height"]
                scale = min(1, 710 / w, 900 / h)
                height = max(1, round(h * scale))
                nodes.append(dict(type="rectangle", x=x, y=y+58, width=max(1, round(w*scale)), height=height,
                                  name=state["id"], fill=dict(type="image", url="./"+state["asset"], mode="fit")))
                offset = 68 + height
                for note in [state["trigger"], *(e["action"]+" → "+e["to"] for e in state["transitions"])]:
                    # Wrap long Korean action labels before the next platform column.
                    for start in range(0, len(note), 44):
                        label(note[start:start+44], x, y+offset, 15)
                        offset += 24
                row_height = max(row_height, offset)
            y += row_height + 48
        y += 40
    width = max((node.get("x", 0) + node.get("width", min(1800, len(node.get("content", ""))*18))
                 for node in nodes), default=800)
    nodes.insert(0, dict(type="rectangle", name="시안 배경", x=-20, y=-8, width=width+48,
                         height=max(100, y+24), fill="#f8fafc"))
    return ("/** @schema 2.11 */\nreturn " + json.dumps(nodes, ensure_ascii=False) + ";\n").encode()


def save(base, index):
    # Publish the receipt only after the corresponding canvas is on disk.
    write(base / "atlas.js", canvas(index))
    write(base / "index.json", (json.dumps(index, indent=2, ensure_ascii=False)+"\n").encode())


def sync_approvals(root, db):
    from design_approval import read_board
    errors = {}
    with locked(root) as (base, index):
        # Release SQLite's read transaction before potentially slow browser renders.
        approvals = db.execute("""
            SELECT a.run, a.revision, u.path, a.project, a.author, a.approved_at, i.repository, i.number
            FROM design_approvals a JOIN ui_reviews u ON u.run=a.run AND u.revision=a.revision
            LEFT JOIN run_issues i ON i.run=a.run
            WHERE u.status='승인' ORDER BY a.rowid""").fetchall()
        with db:
            db.execute("DELETE FROM preferences WHERE key='design_projection_error'")
        for run, revision, path, project, author, date, repository, number in approvals:
            receipt = run + "/" + revision
            if receipt in index["approvals"]:
                continue
            archive = base.parent / "ui-reviews"
            target = archive / path
            try:
                if target.resolve() != target or archive not in target.parents:
                    raise ValueError("승인판 경로를 확인하세요.")
                states = read_board(target, revision, base / "assets")
                meta = dict(author=author, date=date, source="로컬 승인", run=run, revision=revision,
                            issue=f"{repository}#{number}" if repository else "")
                for screen_id in dict.fromkeys(s["screen_id"] for s in states):
                    selected = [s for s in states if s["screen_id"] == screen_id]
                    frames = {s["id"]: s["figma_url"] for s in selected if s.get("figma_url")}
                    provenance = dict(meta, figma_frames=frames) if frames else meta
                    version(index, f"local/{project}/{screen_id}", screen_id, selected, provenance, merge=True)
                index["approvals"][receipt] = "반영" if states else "이전 형식 · 원본 HTML 참조"
            except (ValueError, OSError) as exc:
                errors[receipt] = str(exc)
                # Preserve approval order if two revisions affect the same screen.
                break
        index["projection_errors"] = errors
        return dict(path=str(base / "service.pen"), pending=errors, screens=len(index["screens"]))


def register(db, run, revision, project):
    return db.execute("INSERT OR IGNORE INTO design_approvals VALUES(?,?,?,?,?)",
                      (run, revision, project, getpass.getuser(), now())).rowcount


def _db(root, mode):
    path = workspace.runtime_dir(root) / "workflows.sqlite3"
    if path.resolve() != path:
        raise ValueError("실행 기록 경로를 확인하세요.")
    return sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=10)


def _worker_error(root, error):
    # Keep infrastructure failures visible even when the local canvas is unwritable.
    with closing(_db(root, "rw")) as db, db:
        db.execute("INSERT OR REPLACE INTO preferences VALUES('design_projection_error', ?)", (str(error),))


def queue_projection(root):
    """Wake a detached renderer after the transaction registering an approval commits."""
    try:
        base = directory(root)
        fd = os.open(base / ".projection.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return dict(state="queued", path=str(base / "service.pen"))
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(root), str(fd)],
                             pass_fds=(fd,), start_new_session=True, cwd=root,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            # The child inherits the same open file description and owns the lock.
            os.close(fd)
        return dict(state="queued", path=str(base / "service.pen"))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        try:
            _worker_error(root, exc)
        except (sqlite3.Error, OSError, ValueError):
            pass
        return dict(state="failed", error=str(exc), retry="workflow design-sync")


def _worker(root, guard):
    with os.fdopen(guard, "a"), closing(_db(root, "rw")) as db:
        def latest():
            return db.execute("SELECT COALESCE(MAX(rowid),0) FROM design_approvals").fetchone()[0]

        while True:
            head = latest()
            sync_approvals(root, db)
            # A caller finding us busy may already have added another approval.
            # Release before the final query: a later caller can always wake a worker.
            fcntl.flock(guard, fcntl.LOCK_UN)
            if latest() == head:
                return
            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return


def report(root, db=None):
    """Read one atomically published index and its pending approvals without rendering."""
    base = workspace.runtime_dir(root) / "design-master"
    path = base / "index.json"
    if path.resolve() != path:
        raise ValueError("로컬 전체 시안 인덱스의 경로를 확인하세요.")
    if db is None and (base.parent / "workflows.sqlite3").is_file():
        with closing(_db(root, "ro")) as reader:
            return report(root, reader)
    index = workspace.read_object(path) if path.is_file() else dict(screens={}, sources={}, approvals={})
    pending = {}
    errors = dict(index.get("projection_errors", {}))
    if db is not None:
        for run, revision in db.execute("SELECT run, revision FROM design_approvals ORDER BY rowid"):
            receipt = run + "/" + revision
            if receipt not in index["approvals"]:
                pending[receipt] = errors.get(receipt, "반영 대기")
        failed = db.execute("SELECT value FROM preferences WHERE key='design_projection_error'").fetchone()
        if pending and failed:
            errors["worker"] = failed[0]
    projection = dict(state="failed" if errors else "pending" if pending else "current", count=len(pending),
                      errors=errors)
    return dict(path=str(base/"service.pen"), history=str(path), schedule=index.get("schedule"),
                projection=projection, pending=pending,
                sources={key: {k: v for k, v in source.items() if k != "files"}
                         for key, source in index["sources"].items()},
                screens=[dict(id=key, history=[{k: v for k, v in rev.items() if k != "states"}
                                               for rev in screen["history"]])
                         for key, screen in index["screens"].items()])


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    try:
        _worker(root, int(sys.argv[2]))
    except Exception as exc:
        _worker_error(root, exc)
        raise
