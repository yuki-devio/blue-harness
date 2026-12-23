"""지침의 반복 분석 요구와 깨진 참조를 발견하고 로컬 점검 기록을 관리한다."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re

import inventory
import profiles
import workspace


SCOPE = re.compile(r"(?:모든|전체|전부|전수).{0,26}(?:프로젝트|저장소|레포|코드|문서|파일|정보|소스)|(?:프로젝트|저장소|레포|코드|문서|파일|정보|소스).{0,20}(?:전체|전부)|\b(?:all|every|entire|whole)\s+(?:(?:the|project|source|repository)\s+){0,2}(?:projects?|repositories|repository|files?|documents?|documentation|codebase|sources?|code)\b", re.I)
ACTION = re.compile(r"분석|파악|훑|탐색|읽|검토|스캔|확인|숙지|\b(?:analy[sz]e|inspect|scan|read|review|load|explore|index)\b", re.I)
EXCEPTION = re.compile(r"하지\s*(?:않|말)|(?:읽|분석하|확인하|검토하)지\s*(?:않|말|마)|필요(?:가|는)?\s*없|하지마|금지|필요.{0,8}(?:경우|때만)|초기화.{0,4}(?:에만|때만)|\b(?:never|avoid|only if|do not|don't|no need to)\b", re.I)
REPLACEMENT = "구현 시작 시 오케스트레이터가 인계한 변경 범위·관련 파일·인수 조건을 먼저 확인한다. 해당 경로의 필수 지침을 따르고, 근거가 빠지거나 변경 영향이 확장될 때 추가 조사한다."


def personal_paths(folder):
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    codex_override = codex / "AGENTS.override.md"
    direct = [codex_override if codex_override.is_file() and codex_override.stat().st_size else codex / "AGENTS.md",
              claude / "CLAUDE.md", *(claude / "rules").glob("**/*.md")]
    repo = next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder)
    memory = claude / "projects" / re.sub(r"[^a-zA-Z0-9-]", "-", str(repo)) / "memory"
    direct.append(memory / "MEMORY.md")
    extra = os.environ.get("BLUE_HARNESS_INSTRUCTION_FILES", "")
    direct.extend(Path(name).expanduser() for name in extra.split(os.pathsep) if name and Path(name).suffix.lower() == ".md")
    return direct


def sources(root, index, folder, full):
    record = profiles.current()
    if record:
        roots = {Path(repo["path"]) for repo in record["repositories"].values()}
        checkout = profiles.pinned_checkout()
        if checkout:
            roots.add(checkout)
        if not full:
            roots = {base for base in roots if folder == base or base in folder.parents}
        paths = set()
        for base in roots:
            paths.update(personal_paths(base))
            for parent, dirs, files in os.walk(base if full else folder):
                directory = Path(parent)
                if not profiles.owns_path(directory):
                    dirs[:] = []
                    continue
                dirs[:] = [name for name in dirs if not name.startswith(".") and name not in workspace.SKIP
                           and not (directory / name).is_symlink()]
                paths.update(directory / name for name in files if name.lower() in inventory.GUIDES)
                paths.add(directory / ".claude/CLAUDE.md")
                paths.update((directory / ".claude/rules").glob("**/*.md"))
                if not full:
                    dirs[:] = []
            if not full:
                for directory in folder.parents:
                    if directory != base and base not in directory.parents:
                        break
                    paths.update(directory / name for name in ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"))
                    paths.update((directory / ".claude/rules").glob("**/*.md"))
        return sorted(p for p in paths if p.is_file() and p.resolve() == p and
                      (profiles.owns_path(p) or profiles.detect(p) is None))
    paths = set(personal_paths(folder))
    for p in (folder, *folder.parents):
        if p != root and root not in p.parents:
            break
        paths.update(p / n for n in ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"))
        paths.update((p / ".claude/rules").glob("**/*.md"))
    if full:
        excluded = {root / name for name in index.get("linked_worktrees", [])}
        for project in index.get("projects", []):
            relative = Path(project["path"])
            if not relative.is_absolute() and ".." not in relative.parts:
                paths.update(personal_paths(root / relative))
        for name, dirs, files in os.walk(root):
            parent = Path(name)
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in workspace.SKIP
                       and parent / d not in excluded and not (parent / d).is_symlink()]
            paths.update(parent / f for f in files if f.lower() in inventory.GUIDES)
            paths.add(parent / ".claude/CLAUDE.md")
            paths.update((parent / ".claude/rules").glob("**/*.md"))
    for row in index.get("inventory", {}).get("records", []):
        if row["group"] != "guides" or row.get("kind") == "하네스 규칙":
            continue
        if full or root / row["scope"] in (folder, *folder.parents):
            path = Path(row["path"])
            if not path.is_absolute() and ".." not in path.parts:
                paths.add(root / path)
    return sorted(p for p in paths if p.is_file() and p.resolve() == p)


def inspect(root, index, folder, full):
    findings = []
    scanned = sources(root, index, folder, full)
    for path in scanned:
        display = str(path.relative_to(root)) if root in path.parents else str(path)
        try:
            source = path.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        with source as stream:
            fence = None
            for number, raw in enumerate(stream, 1):
                line = raw.strip()
                if line.startswith(("```", "~~~")):
                    fence = None if fence == line[:3] else line[:3]
                    continue
                if fence or not line or line.startswith(("<!--", ">")):
                    continue
                if SCOPE.search(line) and ACTION.search(line) and not EXCEPTION.search(line):
                    kind = "반복 전체 분석 후보"
                    reason = "이 지침을 매 배정에 적용하면 앞선 분석과 같은 파일을 다시 읽을 수 있습니다."
                    proposal = REPLACEMENT
                elif re.fullmatch(r"@[\w./가-힣-]+\.md", line, re.I) and not (path.parent / line[1:]).exists():
                    kind = "찾을 수 없는 지침 참조"
                    reason = "가져오도록 지정한 로컬 문서가 현재 경로에 없습니다."
                    proposal = "참조 대상의 이동 여부와 이 폴더에 적용할 원본을 확인한 뒤 경로를 수정합니다."
                else:
                    continue
                key = hashlib.sha256(json.dumps([display, kind, line], ensure_ascii=False).encode()).hexdigest()[:16]
                findings.append(dict(id=key, kind=kind, path=display, line=number, excerpt=line[:260],
                                     reason=reason, suggestion=proposal))
    return scanned, findings


def check(db, root, folder, full=False, inspected=None):
    index_file = workspace.state_dir(root) / workspace.INDEX
    index = workspace.read_object(index_file) if index_file.is_file() else {}
    paths, findings = inspected if inspected is not None else inspect(root, index, folder, full)
    now = datetime.now(timezone.utc).isoformat()
    with db:
        if full:
            db.execute("UPDATE health_findings SET active=0")
        else:
            for path in paths:
                display = str(path.relative_to(root)) if root in path.parents else str(path)
                db.execute("UPDATE health_findings SET active=0 WHERE path=?", (display,))
        for item in findings:
            db.execute("""INSERT INTO health_findings(id,path,data,active,seen) VALUES(?,?,?,1,?)
                ON CONFLICT(id) DO UPDATE SET data=excluded.data,active=1,seen=excluded.seen""",
                       (item["id"], item["path"], json.dumps(item, ensure_ascii=False), now))
        if full:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('health_scan',?)", (now,))
    return [dict(item, decision=decision(db, item["id"])) for item in findings]


def decision(db, key):
    return db.execute("SELECT decision FROM health_findings WHERE id=?", (key,)).fetchone()[0]


def report(db):
    items = [dict(json.loads(data), decision=state, checked=seen) for data, state, seen in db.execute(
        "SELECT data,decision,seen FROM health_findings WHERE active=1 ORDER BY path,id")]
    metrics = [dict(step=step, calls=count, largest_prompt_bytes=largest, prior_bytes_sent=sent,
                    prior_bytes_in_full_history=full) for step,count,largest,sent,full in db.execute(
        """SELECT step,COUNT(*),MAX(prompt_bytes),SUM(prior_bytes),SUM(history_bytes)
           FROM (SELECT * FROM prompt_sizes ORDER BY rowid DESC LIMIT 100) GROUP BY step ORDER BY MAX(prompt_bytes) DESC""")]
    scan = db.execute("SELECT value FROM preferences WHERE key='health_scan'").fetchone()
    followups = []
    for run_id, data in db.execute("SELECT id,data FROM runs ORDER BY rowid DESC LIMIT 20"):
        run = json.loads(data)
        counts = {}
        for entry in run["history"]:
            if entry["status"] == "rework":
                step = entry.get("step", "")
                counts[step] = counts.get(step, 0) + 1
        repeats = {step: count for step, count in counts.items() if count >= 2}
        if repeats or run["state"] == "failed":
            followups.append(dict(run=run_id, workflow=run["workflow"], state=run["state"], rework_counts=repeats,
                                  reason=(run.get("reason") or "")[:220]))
    return dict(checked=scan[0] if scan else None, findings=items, recent_prompt_sizes=metrics, recent_run_signals=followups)


def notice(items):
    pending = [r for r in items if r["decision"] != "keep"]
    if not pending:
        return ""
    item = pending[0]
    return (f"Blue Harness 점검 제안 {len(pending)}건 · {item['path']}:{item['line']} · {item['kind']} · {item['id']}\n"
            f"{item['reason']} 제안: {item['suggestion']} 이 부분을 변경할까요? "
            "그대로 두거나 나중에 ‘하네스 정기점검’에서 다시 확인할 수 있습니다.")
