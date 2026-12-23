"""Read linked team design artifacts into the personal canvas without checking out a branch."""
from datetime import date
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time

import design_master as master

FORMATS = {".pen", ".png", ".html", ".htm"}
DEPENDENCIES = FORMATS | {".css", ".jpg", ".jpeg", ".webp", ".svg", ".js", ".woff", ".woff2", ".ttf", ".gif"}
MAX_BYTES = 256 * 1024 * 1024


def git(repo, *args, optional=False):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1")
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env, timeout=100)
    if result.returncode and not optional:
        raise ValueError(f"Git {args[0]} 실패 · 원본 경로와 원격 접근 권한을 확인하세요.")
    return result.stdout.rstrip(b"\n") if not result.returncode else b""


def link(root, path, assets=None, *, local=False, schedule=True, viewport=(1440, 900)):
    if len(viewport) != 2 or not all(0 < x <= 12000 for x in viewport):
        raise ValueError("HTML 뷰포트의 너비와 높이는 1~12000이어야 합니다.")
    if path.is_symlink() or not path.exists():
        raise ValueError("연결할 시안 파일이나 폴더를 확인하세요.")
    path = path.resolve()
    base = master.directory(root)
    if base == path or base in path.parents or path in base.parents:
        raise ValueError("전체 시안 저장 폴더와 분리된 프로젝트 시안 경로를 선택하세요.")
    if path.is_file() and path.suffix.lower() not in FORMATS:
        raise ValueError(".pen, PNG, 정적 HTML 또는 시안 폴더를 지정하세요.")
    parent = path.parent if path.is_file() else path
    if assets and (not assets.is_dir() or assets.resolve().parent != parent or assets.is_symlink()):
        raise ValueError("--assets에는 시안 파일 옆의 자산 폴더를 지정하세요.")
    repo = git(parent, "rev-parse", "--show-toplevel", optional=True).decode()
    remote = branch = ""
    if repo and not local:
        branch_ref = git(repo, "symbolic-ref", "--quiet", "HEAD", optional=True).decode()
        if branch_ref:
            info = git(repo, "for-each-ref", "--format=%(upstream:remotename)%00%(upstream:remoteref)", branch_ref).decode()
            remote, _, branch = info.partition("\0")
    if remote == ".":
        remote = ""
    key = master.sha(os.fsencode(path))[:16]
    config = dict(path=str(path), directory=path.is_dir(), assets=str(assets.resolve()) if assets else "",
                  repo=repo, remote=remote, branch=branch, daily=schedule, viewport=list(viewport))
    with master.locked(root) as (_, index):
        prior = index["sources"].get(key, {})
        index["sources"][key] = {**prior, **config, "last_checked": 0}
    return key


def include(path):
    return (not any(p.startswith(".") or p in {"node_modules", "__pycache__"} for p in path.parts)
            and path.suffix.lower() in DEPENDENCIES)


def capture(config, destination):
    source = Path(config["path"])
    parent = source if config["directory"] else source.parent
    repo = Path(config["repo"]) if config["repo"] else None
    paths = [source] + ([Path(config["assets"])] if config["assets"] else [])
    remote = config["remote"]
    names = {}
    tip = ""
    total = 0
    def copy(rel, data):
        nonlocal total
        total += len(data)
        if total > MAX_BYTES:
            raise ValueError("연결한 시안 자산이 256 MiB를 초과합니다. 연결 범위를 줄이세요.")
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        names[rel] = master.sha(data)
    if remote:
        # Fetch directly into a private ref: users can switch branches or keep local edits.
        ref = "refs/blue-harness/design/" + master.sha((remote+config["branch"]).encode())[:20]
        git(repo, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--", remote,
            "+" + config["branch"] + ":" + ref)
        tip = git(repo, "rev-parse", ref).decode()
        items = git(repo, "ls-tree", "-rlz", tip, "--", *(str(p.relative_to(repo)) for p in paths))
        for item in filter(None, items.split(b"\0")):
            entry, name = item.split(b"\t", 1)
            mode, kind, oid, size = entry.split()
            rel = (repo / os.fsdecode(name)).relative_to(parent)
            if kind != b"blob" or mode == b"120000" or not include(rel):
                continue
            if total + int(size) > MAX_BYTES:
                raise ValueError("연결한 시안 자산 크기를 확인하세요.")
            # Blob bytes must retain trailing newlines.
            data = subprocess.check_output(["git", "-C", str(repo), "cat-file", "blob", oid.decode()])
            copy(rel, data)
    else:
        if not source.exists():
            raise ValueError("연결 경로가 없습니다. 이동 또는 삭제 여부를 확인하세요.")
        for entry in paths:
            files = [entry] if entry.is_file() else (Path(folder)/f for folder, dirs, fs in walk(entry) for f in fs)
            for file in files:
                rel = file.relative_to(parent)
                if not include(rel) or file.resolve() != file or not file.is_file():
                    continue
                if file.stat().st_size + total > MAX_BYTES:
                    raise ValueError("연결한 시안 자산 크기를 확인하세요.")
                copy(rel, file.read_bytes())
        if repo:
            tip = git(repo, "rev-parse", "--verify", "HEAD", optional=True).decode()
    return parent, tip, names


def walk(entry):
    for folder, dirs, files in os.walk(entry):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "node_modules" and not (Path(folder)/d).is_symlink())
        yield folder, dirs, files


def provenance(config, tip, paths):
    author, date, commit = "작성자 미확인", master.now(), ""
    if tip:
        repo = Path(config["repo"])
        relative = [str(p.relative_to(repo)) for p in paths]
        log = git(repo, "log", "-1", "--format=%H%x00%an%x00%aI", tip, "--", *relative)
        dirty = not config["remote"] and git(repo, "status", "--porcelain", "--untracked-files=all", "--", *relative)
        if log and not dirty:
            commit, author, date = log.decode().split("\0")
        elif dirty:
            author = "로컬 변경 · 작성자 미확인"
    return dict(author=author, date=date, commit=commit, source="팀 원본", origin=config["path"])


def update(base, index, key, config):
    from design_pen_export import export_frames
    with tempfile.TemporaryDirectory(prefix="blue-design-") as tmp:
        tmp = Path(tmp).resolve()
        snapshot = tmp/"source"
        snapshot.mkdir()
        parent, tip, names = capture(config, snapshot)
        viewport = config.get("viewport", [1440, 900])
        digest = master.sha(repr((viewport, sorted((str(k), v) for k, v in names.items()))).encode())
        if config.get("digest") == digest:
            return
        entries = [p for p in names if p.suffix.lower() == ".pen"]
        if not entries:
            entries = [p for p in names if p.suffix.lower() in {".html", ".htm"}]
        if not entries:
            entries = [p for p in names if p.suffix.lower() == ".png"]
        source = Path(config["path"])
        if not config["directory"]:
            entries = [Path(source.name)] if Path(source.name) in names else []
        if not entries and "digest" not in config:
            raise ValueError("연결 경로에서 .pen, HTML 또는 PNG 시안을 찾을 수 없습니다.")
        changed = {Path(p) for p in set(config.get("files", {})) | {str(k) for k in names}
                   if config.get("files", {}).get(p) != names.get(Path(p))}
        source_meta = provenance(config, tip, [parent/p for p in changed] or [source])
        prefix = f"team/{key}/"
        rows = {}
        for rel in sorted(entries):
            file = snapshot/rel
            pen = rel.suffix.lower() == ".pen"
            if rel.suffix.lower() in {".html", ".htm"}:
                from design_approval import read_board, render_html
                from ui_html import SourcePage
                states = read_board(file, names[rel], base/"assets") if b'data-screen-id="' in file.read_bytes() else []
                if states:
                    for screen_id in dict.fromkeys(s["screen_id"] for s in states):
                        selected = [s for s in states if s["screen_id"] == screen_id]
                        rows[prefix+str(rel)+"/"+screen_id] = (screen_id, selected, dict(
                            provenance(config, tip, [parent/rel]), revision=digest))
                    continue
                page = SourcePage(snapshot)
                html = page.bundle(file).decode()
                image = render_html(html, *viewport)
                asset = f"assets/{master.sha(image)}.png"
                master.write(base/asset, image)
                state = dict(id=str(rel), title=rel.stem, platform="source", logical_state="original",
                             width=viewport[0], height=viewport[1], trigger="", transitions=[], status="live", asset=asset)
                meta = provenance(config, tip, [parent/p for p in page.files])
                rows[prefix+str(rel)] = (rel.stem, [state], dict(meta, revision=digest))
                continue
            frames = export_frames(file, tmp/master.sha(os.fsencode(rel))[:16]) if pen else [
                dict(id="", title=rel.stem, path=file)]
            affected = [rel, *(p for p in changed if p.suffix.lower() != ".pen")] if pen else [rel]
            meta = provenance(config, tip, [parent/p for p in affected])
            for frame in frames:
                image = Path(frame["path"]).read_bytes()
                if not image.startswith(b"\x89PNG\r\n\x1a\n") or image[12:16] != b"IHDR" or len(image) < 24:
                    raise ValueError(f"PNG 화면을 확인하세요: {rel}")
                w, h = struct.unpack(">II", image[16:24])
                if not w or not h:
                    raise ValueError(f"빈 PNG 화면입니다: {rel}")
                asset = f"assets/{master.sha(image)}.png"
                master.write(base/asset, image)
                screen_id = str(rel) + ("/"+frame["id"] if pen else "")
                state = dict(id=screen_id, title=frame["title"], platform="source", logical_state="original",
                             width=w, height=h, trigger="", transitions=[], status="live", asset=asset)
                rows[prefix+screen_id] = (frame["title"], [state], dict(meta, revision=digest))
        for screen_id in list(index["screens"]):
            if screen_id.startswith(prefix) and screen_id not in rows:
                rows[screen_id] = (index["screens"][screen_id]["label"], [], dict(source_meta, revision=digest))
        for screen_id, (label, states, meta) in rows.items():
            master.version(index, screen_id, label, states, meta, merge=False)
        config.update(digest=digest, files={str(k): v for k, v in names.items()}, tip=tip)


def sync(root, key=None, due=False):
    results = {}
    with master.locked(root) as (base, index):
        for source_id, config in index["sources"].items():
            if key and source_id != key:
                continue
            if due and (not config["daily"] or date.fromtimestamp(config.get("last_checked", 0)) == date.today()):
                continue
            try:
                update(base, index, source_id, config)
                config.update(last_checked=int(time.time()), error="")
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                config["error"] = str(exc)
            results[source_id] = dict(error=config["error"], last_checked=config.get("last_checked", 0))
    return results


if __name__ == "__main__":
    import sys
    import design_followups
    root = Path(sys.argv[1]).resolve()
    if len(sys.argv) == 4:
        import profiles
        import os
        os.environ["BLUE_HARNESS_HOME"] = sys.argv[2]
        os.environ[profiles.SCOPE_ENV] = sys.argv[3]
    results = sync(root, due=True)
    design_followups.daily(root)
    sys.exit(int(any(row["error"] for row in results.values())))
