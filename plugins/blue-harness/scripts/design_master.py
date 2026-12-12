"""Build the private Pen canvas from approved comparisons and linked design sources."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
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
    base = workspace.prepare_local_state(root) / "runtime/design-master"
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
    # The index is authoritative. Regenerate the projection after an interrupted write.
    write(base / "index.json", (json.dumps(index, indent=2, ensure_ascii=False)+"\n").encode())
    write(base / "atlas.js", canvas(index))


def sync_approvals(root, db):
    from design_approval import read_board
    errors = {}
    with locked(root) as (base, index):
        for run, revision, path, project, author, date in db.execute("""
            SELECT a.run, a.revision, u.path, a.project, a.author, a.approved_at
            FROM design_approvals a JOIN ui_reviews u ON u.run=a.run AND u.revision=a.revision
            WHERE u.status='승인' ORDER BY a.rowid"""):
            receipt = run + "/" + revision
            if receipt in index["approvals"]:
                continue
            archive = base.parent / "ui-reviews"
            target = archive / path
            try:
                if target.resolve() != target or archive not in target.parents:
                    raise ValueError("승인판 경로를 확인하세요.")
                states = read_board(target, revision, base / "assets")
                issue = db.execute("SELECT repository, number FROM run_issues WHERE run=?", (run,)).fetchone()
                meta = dict(author=author, date=date, source="로컬 승인", run=run, revision=revision,
                            issue=f"{issue[0]}#{issue[1]}" if issue else "")
                for screen_id in dict.fromkeys(s["screen_id"] for s in states):
                    selected = [s for s in states if s["screen_id"] == screen_id]
                    version(index, f"local/{project}/{screen_id}", screen_id, selected, meta, merge=True)
                index["approvals"][receipt] = "반영" if states else "이전 형식 · 원본 HTML 참조"
            except (ValueError, OSError) as exc:
                errors[receipt] = str(exc)
                # Preserve approval order if two revisions affect the same screen.
                break
        return dict(path=str(base / "service.pen"), pending=errors, screens=len(index["screens"]))


def register(db, run, revision, project):
    return db.execute("INSERT OR IGNORE INTO design_approvals VALUES(?,?,?,?,?)",
                      (run, revision, project, getpass.getuser(), now())).rowcount


def report(root):
    with locked(root) as (base, index):
        return dict(path=str(base/"service.pen"), history=str(base/"index.json"), schedule=index.get("schedule"),
                    sources={key: {k: v for k, v in source.items() if k != "files"}
                             for key, source in index["sources"].items()},
                    screens=[dict(id=key, history=[{k: v for k, v in rev.items() if k != "states"}
                                                   for rev in screen["history"]])
                             for key, screen in index["screens"].items()])
