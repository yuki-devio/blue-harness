"""워크스페이스의 실행별 자료를 하나의 작업 폴더에서 찾게 한다."""
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import quote

import activity


def directory(runtime, run_id):
    return runtime / "tasks" / activity.document_path(runtime, run_id).stem


def link(folder, name, target):
    alias = folder / name
    if alias.is_symlink():
        return alias.resolve() == target
    if alias.exists():
        return False
    try:
        alias.symlink_to(os.path.relpath(target, folder), target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        return False
    return True


def publish(db, runtime, run_id, run, events):
    folder = directory(runtime, run_id)
    if folder != folder.resolve():
        raise ValueError("작업 폴더 경로를 확인하세요.")
    folder.mkdir(parents=True, exist_ok=True)
    artifacts = folder / "artifacts"
    if artifacts != artifacts.resolve():
        raise ValueError("작업 자료 폴더 경로를 확인하세요.")
    artifacts.mkdir(exist_ok=True)
    title = (run or {}).get("task")
    if not title:
        for event in reversed(events):
            message = event.partition(" | ")[2]
            if message.startswith(activity.COORDINATOR):
                title = json.loads(message[len(activity.COORDINATOR):]).get("task")
                if title:
                    break
    journal = activity.document_path(runtime, run_id)
    def reference(label, path):
        return f"[{label}]({quote(os.path.relpath(path, folder))})"

    sections = ["# " + " ".join((title or run_id).split())[:180], f"실행 ID · `{run_id}`"]
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "run_issues" in tables:
        issue = db.execute("SELECT repository,number FROM run_issues WHERE run=?", (run_id,)).fetchone()
        if issue:
            repo, number = issue
            if re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", repo) and type(number) is int:
                by_issue = runtime / "tasks/by-issue" / repo / str(number)
                if by_issue == by_issue.resolve():
                    by_issue.mkdir(parents=True, exist_ok=True)
                    link(by_issue, folder.name, folder)
            sections.append(f"담당 이슈 · [{repo}#{number}](https://github.com/{quote(repo)}/issues/{number})")
            legacy = runtime / "tasks/by-issue" / f"issue-{number}" / "artifacts"
            if type(number) is int and legacy.is_dir() and legacy.resolve() == legacy:
                sections.append(reference(f"이전 자료 · 이슈 번호 {number}로 수집됨 (저장소 확인 필요)", legacy))
    sections.append(reference("작업일지 · 계획, 에이전트 배정 및 검증 기록", journal))
    sections.append(reference("작업 자료 · 캡처와 실행 로그", artifacts))
    archive = runtime / "ui-reviews"
    boards = []
    if "ui_reviews" in tables:
        boards = list(db.execute("SELECT version,path,status FROM ui_reviews WHERE run=? ORDER BY rowid DESC", (run_id,)))
    draft = (run or {}).get("ui_draft")
    if draft and all(str(archive / name) != str(Path(draft) / "comparison.html") for _, name, _ in boards):
        target = Path(draft)
        if archive in target.parents and target == target.resolve():
            boards.insert(0, (target.name, str((target / "comparison.html").relative_to(archive)), "작업 사본"))
    for version, name, state in boards:
        board = archive / name
        if board.resolve() != board or archive not in board.parents or not board.parent.is_dir():
            continue
        view = board.parent
        if re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", version):
            aliases = folder / "ui"
            if aliases == aliases.resolve():
                aliases.mkdir(exist_ok=True)
                if link(aliases, version, view):
                    view = aliases / version
        links = []
        if board.is_file():
            links.append(reference("HTML 비교서", view / board.name))
        for path in ("draft.pen", "pen/draft.pen"):
            if (board.parent / path).is_file():
                links.append(reference("Pen 캔버스", view / path))
                break
        sections.append(f"**시안 {version} · {state}**　" + " · ".join(links or [reference("작업 폴더", view)]))
    if "reports" in tables:
        for key, step in db.execute("SELECT id,step FROM reports WHERE run=? ORDER BY rowid", (run_id,)):
            if re.fullmatch("[a-f0-9]{64}", key):
                sections.append(reference(activity.STEPS.get(step, step) + " 보고서", runtime / "reports" / (key + ".html")))
    text = "\n\n".join(sections) + "\n"
    index = folder / "README.md"
    if index.is_symlink():
        raise ValueError("작업 색인 파일 경로를 확인하세요.")
    if not index.is_file() or index.read_text(encoding="utf-8") != text:
        with tempfile.NamedTemporaryFile(mode="w", dir=folder, encoding="utf-8", delete=False) as out:
            out.write(text)
        Path(out.name).replace(index)
    return folder
