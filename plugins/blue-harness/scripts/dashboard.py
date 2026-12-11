"""Local, read-only views of the active workspace's SQLite history and journals."""
from contextlib import closing, ExitStack
from datetime import datetime
import fcntl
import hashlib
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import re
from itertools import groupby
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs, urlencode, urlsplit

import activity
import workspace
import harness_history
import monitor
import workers

STYLE = Path(__file__).with_name("dashboard.css")
STATES = {"ready": "준비", "started": "진행 중", "running": "진행 중", "completed": "완료",
          "waiting": "결정·작업 대기", "failed": "실패", "interrupted": "중단",
          "cancelled": "취소", "recorded": "기록됨"}


def esc(text):
    return html.escape(str(text), quote=True)


def href(path, run_id):
    return path + "?" + urlencode({"id": run_id})


def tag(state):
    return f'<span class="status {esc(state)}">{esc(STATES.get(state, state))}</span>'


def local_time(value):
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return value


def tree_html(item):
    notes = "".join("<li>" + log_text(note) + "</li>" for note in item["notes"])
    children = "".join(tree_html(child) for child in item["children"])
    return (f'<li class="node"><div class="node-title">{esc(item["title"])}</div>'
            + (f'<ul class="notes">{notes}</ul>' if notes else "")
            + (f'<ol class="branch">{children}</ol>' if children else "") + "</li>")


NAV = (("/active", "오케스트레이션", "tasks"), ("/history", "작업 이력", "history"),
       ("/agents", "에이전트 로그", "agents"), ("/mcp", "MCP 연결", "mcp"), ("/sources", "데이터 원본", "database"))
ICONS = {
    "nodes": '<rect x="2" y="8" width="5" height="5" rx="1"/><rect x="13" y="2" width="5" height="5" rx="1"/><rect x="13" y="13" width="5" height="5" rx="1"/><path d="M7 10.5h3V4.5h3m-3 6v5h3"/>',
    "wait": '<circle cx="10" cy="10" r="7"/><path d="M8 7v6m4-6v6"/>',
    "check": '<circle cx="10" cy="10" r="7"/><path d="m6 10 3 3 5-6"/>',
    "tasks": '<rect x="3" y="4" width="14" height="13" rx="2"/><path d="M6 8h8M6 12h5"/>',
    "history": '<circle cx="10" cy="10" r="7"/><path d="M10 6v5l3 2"/>',
    "agents": '<rect x="2" y="5" width="16" height="11" rx="2"/><path d="M6 9l2 2-2 2m4 0h4"/>',
    "database": '<ellipse cx="10" cy="5" rx="7" ry="3"/><path d="M3 5v10c0 4 14 4 14 0V5M3 10c0 4 14 4 14 0"/>',
    "mcp": '<path d="M7 2v4m6-4v4M5 6h10v3a5 5 0 0 1-10 0zM10 14v4"/>',
}


def page(root, title, body, section="/history", refresh=False):
    nav = []
    for path, label, icon in NAV:
        if path in {"/active", "/mcp"}:
            group = "워크스페이스" if path == "/active" else "시스템"
            nav.append(f'<span class="nav-group">{group}</span>')
        active = ' aria-current="page"' if section == path else ""
        svg = '<svg viewBox="0 0 20 20" aria-hidden="true">' + ICONS[icon] + '</svg>'
        nav.append(f'<a href="{path}"{active}>{svg}{label}</a>')
    section_name = dict((p, name) for p, name, _ in NAV).get(section, title)
    return ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            + ('<meta http-equiv="refresh" content="15">' if refresh else '') +
            '<link rel="stylesheet" href="/dashboard.css"><title>' + esc(title) + ' · Blue Harness</title></head><body>'
            '<aside><a class="brand" href="/"><i aria-hidden="true"><svg viewBox="0 0 24 24"><path d="m12 3 8 5-8 5-8-5zm-8 9 8 5 8-5m-16 5 8 5 8-5"/></svg></i>Blue Harness</a>'
            '<nav aria-label="운영 메뉴">' + "".join(nav) + '</nav></aside>'
            '<div class="shell"><header><strong>운영 콘솔</strong><div class="workspace">'
            '<span class="indicator"></span>워크스페이스 <b title="' + esc(root) + '">' + esc(root.name or root) +
            '</b></div></header><main><div class="crumb">워크스페이스 <span>›</span> ' + esc(section_name) +
            '</div>' + body + '</main></div></body></html>')


def table(headers, records, empty):
    columns = "".join('<th scope="col">' + esc(label) + '</th>' for label in headers)
    body = "".join("<tr>" + "".join("<td>" + cell + "</td>" for cell in row) + "</tr>" for row in records)
    if not body:
        body = f'<tr><td class="empty" colspan="{len(headers)}">{esc(empty)}</td></tr>'
    return '<div class="scroll"><table><thead><tr>' + columns + '</tr></thead><tbody>' + body + '</tbody></table></div>'


def log_text(value):
    text = str(value or "—")
    if len(text) <= 100 and "\n" not in text:
        return esc(text)
    preview = " ".join(text.split())[:96]
    return '<details class="log-note"><summary>' + esc(preview) + '…</summary><pre>' + esc(text) + '</pre></details>'


def task_title(request):
    """Use the supplied headline or an extract from the request. Keep the source untouched."""
    clean = re.sub(r"<!--.*?(?:-->|$)", "", request, flags=re.S)
    clean = re.sub(r"\[([^\]\n]+)\]\(https?://[^)\n]+\)", r"\1", clean)
    lines = [line.strip() for line in clean.splitlines() if line.strip()]
    if not lines:
        return "제목 없는 작업"
    title = re.sub(r"^#{1,6}\s+", "", lines[0])
    if len(title) > 78:
        title = re.split(r"(?<=[.!?。])\s+|\s+#{2,6}\s+", title, maxsplit=1)[0]
    # An issue number alone identifies the ticket but says little about its purpose.
    if re.fullmatch(r"(?:GitHub\s*)?#\d+(?:\s+(?:구현|작업|수정))?[.!]?", title, re.I):
        goal = re.search(r"(?:^|\s)#{1,6}\s+(?:목표|작업 목표|Goal)\s+([^\n#]+)", clean, re.I)
        remainder = goal[1] if goal else clean.partition(title)[2]
        for sentence in re.split(r"(?<=[.!?。])\s+|\n+", remainder.strip()):
            # Skip prerequisite/branch/path references before the first description.
            if sentence and not re.match(r"(?:선행\s|브랜치\s|커밋\s|\.?/?[\w.-]+/|https?://|#{2,6}\s)", sentence):
                title = title.rstrip(".!") + " · " + sentence
                break
    title = " ".join(title.split())
    if len(title) <= 78:
        return title
    prefix = title[:77]
    boundary = prefix.rfind(" ")
    return (prefix[:boundary] if boundary > 52 else prefix).rstrip() + "…"


def request_section(request, title):
    if request == title:
        return ""
    return ('<details class="panel request-body"><summary>작업 요청 원문</summary>'
            '<pre>' + esc(request) + '</pre></details>')


def anchor(path, key, label):
    return f'<a class="link" href="{esc(href(path, key))}">{esc(label)}</a>'


def heading(title, live_link=""):
    return '<div class="heading"><h1>' + esc(title) + '</h1><a class="button" href="">새로고침</a>' + live_link + '</div>'


PAGE_SIZE = 35


def pager(path, query, number, more):
    def link(n, label):
        url = path + "?" + urlencode({**query, "page": n})
        return f'<a class="button" href="{esc(url)}">{label}</a>'
    return ('<div class="pager">' + (link(number - 1, "이전") if number > 1 else "") +
            f'<span>{number} 페이지</span>' + (link(number + 1, "다음") if more else "") + '</div>')


def search_form(path, query, states=(), sources=()):
    def select(key, choices, label):
        opts = "".join(f'<option value="{esc(value)}"' + (' selected' if query.get(key, "") == value else '') +
                       '>' + esc(text) + '</option>' for value, text in choices)
        return f'<label>{label}<select name="{key}">{opts}</select></label>'
    keep = "".join(f'<input type="hidden" name="{k}" value="{esc(query[k])}">' for k in ("run", "live") if k in query)
    search = '<label>검색어<input type="search" name="q" placeholder="작업명 또는 키워드" value="' + esc(query.get("q", "")) + '"></label>'
    return ('<form class="filters" method="get" action="' + path + '">' + keep +
            (select("state", states, "작업 상태") if states else "") +
            (select("source", sources, "기록 출처") if sources else "") + search +
            '<button type="submit">조회</button><a class="button" href="' + path + '">초기화</a></form>')


def metadata(run_id, run, external, last):
    source = "Orca" if run_id.startswith("orca:") else ("Blue Harness" if run else "CLI 세션")
    state = (run or {}).get("state", "recorded")
    task = ((run or {}).get("policy_return") or run or {}).get("task")
    if external:
        state, task = external["state"], external["task"]
    flow = (run or {}).get("workflow")
    return dict(id=run_id, task=task or run_id, source=source, state=state,
                flow=activity.WORKFLOWS.get(flow, flow) or "", project=(run or {}).get("project", ""), time=local_time(last.partition("]")[0].lstrip("[")))


def current_state(runtime, run):
    if run and run["state"] in {"running", "ready"}:
        lock = runtime / (hashlib.sha256(("run:" + run["id"]).encode()).hexdigest() + ".lock")
        try:
            with lock.open("rb") as guard:
                fcntl.flock(guard, fcntl.LOCK_SH | fcntl.LOCK_NB)
            run["state"] = "interrupted"
        except FileNotFoundError:
            run["state"] = "interrupted"
        except BlockingIOError:
            pass
    return run


def catalog(db, runtime):
    rows = []
    names = set()
    if db:
        # Select just the latest event of each kind before joining the larger run snapshots.
        query = """WITH latest AS (
                       SELECT run,max(seq) seq,
                         max(CASE WHEN instr(message,?)>0 THEN seq END) coordinator,
                         max(CASE WHEN instr(message,?)>0 THEN seq END) worker
                       FROM events GROUP BY run)
                   SELECT l.run,r.data,e.message,c.message,w.message FROM latest l
                   JOIN events e ON e.seq=l.seq LEFT JOIN events c ON c.seq=l.coordinator
                   LEFT JOIN events w ON w.seq=l.worker LEFT JOIN runs r ON r.id=l.run ORDER BY l.seq DESC"""
        for run_id, data, last, coordinator, worker in db.execute(query, (" | " + activity.COORDINATOR,
                                                                         " | " + workers.PREFIX)):
            names.add(activity.document_path(runtime, run_id).name)
            run = current_state(runtime, json.loads(data)) if data else None
            payload = (coordinator or "").partition(" | ")[2]
            external = json.loads(payload[len(activity.COORDINATOR):]) if payload.startswith(activity.COORDINATOR) else None
            row = metadata(run_id, run, external, last)
            header, _, payload = (worker or "").partition(" | ")
            if payload.startswith(workers.PREFIX):
                latest_worker = json.loads(payload[len(workers.PREFIX):])
                role = latest_worker.get("role")
                row["role"] = activity.AGENTS.get(role, role)
                flow = header.split(" ")[-1]
                if not row["flow"]:
                    row["flow"] = activity.WORKFLOWS.get(flow, "")
            rows.append(row)
    journals = runtime / "journals"
    if journals.is_dir() and not journals.is_symlink():
        for path in sorted(journals.glob("*.md")):
            if path.name not in names and path.is_file() and not path.is_symlink():
                rows.append(dict(id=path.name, task=path.stem, source="저장된 문서", state="recorded",
                                 flow="", time=datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                                 archive=True))
    return rows


ACTIVE = {"running", "started", "ready", "waiting", "queued", "paused", "awaiting_plan", "awaiting_review",
          "awaiting_inputs", "question", "pausing", "project_pausing", "cancelling", "blocked"}
STATES.update(ended="실행 종료", done="완료", queued="배정 대기", awaiting_plan="계획 검토 대기", awaiting_review="리뷰 대기",
              connected="연결됨", offline="연결 종료 · 신호 없음", paused="일시 중지", blocked="차단", awaiting_inputs="입력 대기", question="결정 대기")


def workspace_rows(root, db, runtime, history):
    rows = catalog(db, runtime)
    for task in history.tasks():
        rows.append(dict(id=task["id"], task=task["title"], source="로컬 하네스", external=True,
                         state=task["status"], flow=task["stage"], project=Path(task["path"]).relative_to(root),
                         time=harness_history.timestamp(task["updated"])))
    return sorted(rows, key=lambda r: r["time"], reverse=True)


def index(root, rows, query, number):
    path = "/history"
    states = [("", "전체 상태")] + [(v, STATES.get(v, v)) for v in sorted({r["state"] for r in rows})]
    sources = [("", "전체 출처")] + [(v, v) for v in sorted({r["source"] for r in rows})]
    search = query.get("q", "").casefold()
    rows = [r for r in rows if (not query.get("state") or r["state"] == query["state"]) and
            (not query.get("source") or r["source"] == query["source"]) and
            search in " ".join(str(r.get(k, "")) for k in ("id", "task", "flow", "project")).casefold()]
    start = (number - 1) * PAGE_SIZE
    records = []
    for row in rows[start:start + PAGE_SIZE]:
        target = "/task" if row.get("external") else ("/archive" if row.get("archive") else "/run")
        records.append([tag(row["state"]), anchor(target, row["id"], task_title(row["task"])), esc(row["source"]),
                        esc(row["flow"] or "—"), esc(row.get("role") or "—"), esc(row.get("project") or "—"), esc(row["time"])])
    title = "작업 이력"
    body = heading(title) + search_form(path, query, states, sources) + f'<h2>조회 결과 <em>{len(rows):,}건</em></h2>'
    empty = "조건에 맞는 작업이 없습니다." if any(query.get(k) for k in ("q", "state", "source")) else "아직 실행 기록이 없습니다."
    body += '<section class="panel work-history">' + table(["상태", "작업명", "조정자", "워크플로우 · 단계", "최근 역할", "프로젝트", "최근 활동"], records, empty)
    return page(root, title, body + pager(path, query, number, start + PAGE_SIZE < len(rows)) + "</section>", path)


def glyph(name):
    return '<svg class="glyph" aria-hidden="true" viewBox="0 0 20 20">' + ICONS[name] + '</svg>'


def worker_label(worker):
    return activity.AGENTS.get(worker["role"], worker["role"]) or workers.KINDS.get(worker["kind"], "워커")


def node_card(title, state, subtitle, kind, target):
    icon = "nodes" if kind == "coordinator" else "agents"
    return (f'<a class="map-node {kind}" href="{esc(target)}"><div class="node-line"><i>{glyph(icon)}</i>'
            f'<strong>{esc(title)}</strong></div><small>{esc(subtitle)}</small>{tag(state)}</a>')


def worker_anchor(key):
    return "worker-" + hashlib.sha256(key.encode()).hexdigest()


def assignment_map(selected, by_id):
    if not selected:
        return ('<div class="map-empty"><svg viewBox="0 0 130 58" aria-hidden="true">'
                '<path d="M23 30h27q7 0 7-7v-6q0-7 7-7h34M57 25v16q0 7 7 7h34"/>'
                '<rect x="3" y="20" width="24" height="20" rx="5"/><rect x="98" y="2" width="26" height="17" rx="4"/>'
                '<rect x="98" y="39" width="26" height="17" rx="4"/></svg>'
                '<strong>진행 중인 실행이 없습니다</strong><small>워크스페이스에서 작업을 시작하면 배정 흐름이 표시됩니다.</small></div>')
    children = monitor.hierarchy(by_id)
    def branch(key):
        w = by_id[key]
        skill = activity.SKILLS.get(w["skill"], w["skill"])
        subtitle = " · ".join(filter(None, [activity.RUNTIMES.get(w["runtime"], w["runtime"]), skill]))
        return '<li>' + node_card(worker_label(w), w["state"], subtitle or w["id"], "worker", "#" + worker_anchor(key)) + descendants(key) + '</li>'

    def descendants(key):
        keys = children.get(key, [])
        return '<ul>' + ''.join(branch(child) for child in keys) + '</ul>' if keys else ''

    owner = selected["source"]
    title = owner + " 오케스트레이터" if owner != "CLI 세션" else owner
    root_card = node_card(title, selected["state"], selected["id"], "coordinator",
                          href("/task" if selected.get("external") else "/run", selected["id"]))
    return ('<div class="map-scroll" tabindex="0" aria-label="에이전트 배정 그래프"><ul class="map-tree"><li>'
            + root_card + descendants("") + '</li></ul></div>')


def observed_sessions(db, rows):
    # Older Dispatch-only runs and standalone CLI roles have no coordinator record.
    untracked = {r["id"]: r for r in rows if r["state"] == "recorded" and not r.get("archive")}
    if not db or not untracked:
        return
    events = db.execute("""SELECT e.run,e.message FROM events e LEFT JOIN runs r ON r.id=e.run
                           WHERE r.id IS NULL AND instr(e.message,?)>0 ORDER BY e.run,e.seq""",
                        (" | " + workers.PREFIX,))
    for run_id, group in groupby(events, key=lambda row: row[0]):
        if run_id in untracked:
            states = {w["state"] for w in monitor.blue_workers(line for _, line in group).values()}
            if "running" in states or "waiting" in states:
                untracked[run_id]["state"] = "running" if "running" in states else "waiting"


def overview(root, db, history, rows, query):
    observed_sessions(db, rows)
    current = [r for r in rows if r["state"] in ACTIVE]
    def choice(row):
        return ("harness/" if row.get("external") else "blue/") + row["id"]

    focus = query.get("run")
    selected = next((r for r in rows if not r.get("archive") and choice(r) == focus), None)
    if not selected and current:
        selected = current[0]
    choices = list(current)
    if selected and selected not in choices:
        choices.insert(0, selected)

    by_id = {}
    reason = ""
    upcoming = []
    if selected and selected.get("external"):
        by_id = monitor.local_workers(history, selected["id"])
    elif selected and db:
        run, events = activity.journal_snapshot(db, root, selected["id"], None)
        by_id = monitor.blue_workers(events)
        reason = (run or {}).get("reason") or ""
        if run:
            stage = run.get("current") or {}
            current_worker = stage.get("worker")
            if selected["state"] in ACTIVE:
                flags = run.get("flags", {})
                for step in run.get("steps", [])[run.get("cursor", 0):]:
                    if step.get("id") == stage.get("step") and current_worker:
                        continue
                    if step.get("when") and not flags.get(step["when"]) or flags.get(step.get("unless")):
                        continue
                    if step.get("agent"):
                        upcoming.append(step)
                if stage.get("resource"):
                    reason = "공용 QA 환경 · " + stage["resource"]
            for w in by_id.values():
                # A resumed local step starts a new CLI worker for the same assignment.
                if w["kind"] == "cli" and w["id"] != current_worker and w["state"] == "waiting":
                    w["state"] = "ended"
    if selected and selected["state"] not in ACTIVE:
        for w in by_id.values():
            if w["state"] in {"waiting", "running"}:
                w["state"] = "ended"
    waiting = [w for w in by_id.values() if w["state"] == "waiting"]
    live = query.get("live", "1") == "1"
    params = {"live": "0" if live else "1"}
    if selected:
        params["run"] = choice(selected)
    toggle = "/active?" + urlencode(params)
    body = ('<div class="monitor-heading"><div><h1>오케스트레이션</h1><p>현재 작업과 에이전트 배정 현황</p></div>'
            f'<a class="live-toggle" href="{esc(toggle)}" title="자동 갱신 전환">'
            f'<span class="pulse {"on" if live else ""}"></span>{"15초 자동 갱신" if live else "자동 갱신 꺼짐"}</a></div>')

    metrics = [("현재 작업", len(current), "워크스페이스 전체", "nodes", "purple"),
               ("실행 중 에이전트", sum(w["state"] == "running" for w in by_id.values()), "선택한 실행", "agents", "mint"),
               ("대기 에이전트", len(waiting), "선택한 실행", "wait", "amber"),
               ("완료 에이전트", sum(w["state"] == "completed" for w in by_id.values()), "선택한 실행", "check", "blue")]
    body += '<div class="metric-grid">' + ''.join(
        f'<section class="metric {color}"><div><span>{esc(label)}</span><i>{glyph(icon)}</i></div>'
        f'<strong>{count}</strong><small>{scope}</small></section>' for label, count, scope, icon, color in metrics) + '</div>'
    if choices:
        options = ''.join(f'<option value="{esc(choice(r))}"' + (' selected' if r is selected else '') + '>'
                          + esc(task_title(r["task"]) + " · " + r["id"]) + '</option>' for r in choices)
        body += ('<form class="run-picker" action="/active"><label for="run-choice">실행 선택</label>'
                 f'<select id="run-choice" name="run">{options}</select><input type="hidden" name="live" value="{int(live)}">'
                 '<button>보기</button></form>')
    detail_link = ""
    if selected:
        detail_link = anchor("/task" if selected.get("external") else "/run", selected["id"], "실행 상세 ↗")
    task = task_title(selected["task"]) if selected else root.name
    body += ('<div class="monitor-grid"><section class="module"><div class="module-head"><div><h2>에이전트 배정 흐름</h2>'
             f'<small>{esc(task)}</small></div>{detail_link}</div><div class="canvas">'
             + assignment_map(selected, by_id) + '</div></section>')
    pending = [(worker_label(w), w["detail"] or w["id"]) for w in waiting]
    if (selected and (selected["state"] in ACTIVE - {"running", "started"} or reason.startswith("공용 QA 환경"))
            and not any(reason == detail for _, detail in pending)):
        pending.insert(0, (task, reason or STATES.get(selected["state"], selected["state"])))
    body += ('<section class="module queue"><div class="module-head"><h2>대기열</h2>'
             f'<span class="count">{len(pending)}</span></div>')
    if pending:
        body += '<ul>' + ''.join(f'<li><i>{glyph("wait")}</i><div><strong>{esc(label)}</strong>'
                                 f'<p>{esc(detail)}</p></div></li>' for label, detail in pending) + '</ul>'
    else:
        body += '<div class="quiet">' + glyph("check") + '<strong>대기 항목 없음</strong></div>'
    if upcoming:
        body += '<div class="upcoming"><strong>배정 예정</strong><ol>' + ''.join(
            '<li>' + esc(activity.AGENTS.get(s["agent"], s["agent"])) + '<small>' +
            esc(activity.STEPS.get(s["id"], s["id"])) + '</small></li>' for s in upcoming) + '</ol></div>'
    body += '</section></div><section class="module roster"><div class="module-head"><h2>에이전트 현황</h2>'
    body += f'<span class="count">{len(by_id)}</span></div>'
    records = []
    for w in sorted(by_id.values(), key=lambda w: w["time"], reverse=True):
        role = f'<strong id="{worker_anchor(w["id"])}">' + esc(worker_label(w)) + '</strong><small>' + esc(w["id"]) + '</small>'
        records.append([role, tag(w["state"]), esc(activity.SKILLS.get(w["skill"], w["skill"]) or "—"),
                        esc(activity.RUNTIMES.get(w["runtime"], w["runtime"]) or "—"),
                        log_text(w["detail"]), esc(local_time(w["time"]))])
    body += table(["에이전트", "보고 상태", "스킬", "실행기", "최근 활동", "기록 시각"], records,
                  "선택한 실행에 배정된 에이전트 기록이 없습니다.") + '</section>'
    return page(root, "오케스트레이션", body, "/active", refresh=live)


def detail(root, run_id, run, events):
    latest = None
    for event in reversed(events):
        value = event.partition(" | ")[2]
        if value.startswith(activity.COORDINATOR):
            latest = json.loads(value[len(activity.COORDINATOR):])
            break
    info = metadata(run_id, run, latest, events[-1] if events else "")
    title = task_title(info["task"])
    tree, links = activity.execution_tree(run_id, run, events)
    body = (f'<a href="/history" class="crumb">← 실행 목록</a><div class="heading"><div><h1>{esc(title)}</h1>'
            f'<p class="meta">{esc(info["source"])} · {esc(run_id)} · {esc(info["time"])}</p></div>{tag(info["state"])}</div>'
            f'<div class="actions"><a class="button" href="{esc(href("/run", run_id))}">새로고침</a>'
            f'<a class="button primary" href="{esc(href("/journal", run_id))}">Markdown 다운로드</a></div>')
    body += request_section(info["task"], title)
    if links:
        anchors = [f'<a class="issue" href="{esc(url)}">{esc(label)}{" · 댓글" if "#issuecomment" in url else ""}</a>'
                   for url, label in links.items()]
        body += '<section class="related"><h2>관련 이슈</h2>' + " ".join(anchors) + '</section>'
    body += '<section class="panel"><h2>실행 및 인계 구조</h2><ol class="tree">' + tree_html(tree) + '</ol></section>'
    if run and run.get("applied_policies"):
        body += '<section class="panel"><h2>반영된 정책</h2>'
        for policy in run["applied_policies"]:
            body += (f'<article><h3>{esc(policy["topic"])}</h3><p>승인된 결정 · {esc(policy["decision"])}</p>'
                     f'<p>원본 · {esc(policy["source"])} · {esc(policy["locator"])}</p>'
                     f'<p>수정 결과 · {esc(policy["summary"])}</p></article>')
        body += "</section>"
    receipts = [line.partition(" | ")[2] for line in events if line.partition(" | ")[2].startswith("GitHub ")]
    if receipts:
        body += '<section class="panel"><h2>이슈 활동</h2><ul class="timeline">' + "".join(
            f"<li>{esc(note)}</li>" for note in receipts) + "</ul></section>"
    log_url = "/agents?" + urlencode({"run": run_id})
    body += '<div class="actions"><a class="button" href="' + esc(log_url) + '">이 실행의 에이전트 로그</a></div>'
    lines = [activity.timeline_entry(event) for event in events]
    body += '<section class="panel"><details><summary>시간순 실행 기록</summary><ol class="timeline">' + "".join(
        f'<li>{esc(line)}</li>' for line in lines if line) + '</ol></details></section>'
    if run and run.get("history"):
        body += '<section class="panel"><details><summary>단계 결과와 검증 근거</summary>'
        for step in run["history"]:
            body += '<article><h3>' + esc(activity.STEPS.get(step["step"], step["step"])) + ' · ' + esc(step["status"]) + '</h3>'
            for text in [step.get("summary"), *step.get("evidence", [])]:
                if text:
                    body += '<p>' + esc(text) + '</p>'
            if step.get("report"):
                body += '<pre>' + esc(json.dumps(step["report"], ensure_ascii=False, indent=2)) + '</pre>'
            body += '</article>'
        body += '</details></section>'
    return page(root, title, body)


def worker_rows(db, needle, offset, *, mcp=False, run_id=None):
    if not db:
        return []
    # The structured events coexist with older plain-language journal entries.
    pattern = " | " + workers.PREFIX
    condition = " AND instr(message,'mcp__')>0" if mcp else ""
    cursor = db.execute("""SELECT run,message FROM events WHERE instr(message,?)>0
                        AND (? IS NULL OR run=?) AND instr(lower(run||' '||message),lower(?))>0""" + condition + " ORDER BY seq DESC",
                        (pattern, run_id, run_id, needle))
    found = []
    for run_id, line in cursor:
        header, _, payload = line.partition(" | ")
        if not payload.startswith(workers.PREFIX):
            continue
        data = json.loads(payload[len(workers.PREFIX):])
        if mcp:
            name = data.get("tool") or ""
            if not name:
                match = re.search(r"^도구 호출 \((mcp__[^()]+)\)", data.get("detail", ""))
                name = match.group(1) if match else ""
            parts = name.split("__", 2)
            if len(parts) != 3 or parts[0] != "mcp":
                continue
            data.update(server=parts[1], tool_name=parts[2])
        if offset:
            offset -= 1
            continue
        found.append((run_id, local_time(header.partition("]")[0].lstrip("[")), data))
        if len(found) > PAGE_SIZE:
            break
    return found


def agents(root, db, history, query, number):
    offset = (number - 1) * PAGE_SIZE
    needle = query.get("q", "")
    source = query.get("source", "blue")
    sources = [("blue", "Blue Harness · 워커"), ("harness", "로컬 하네스 · 에이전트")]
    body = heading("에이전트 로그") + search_form("/agents", {**query, "source": source}, sources=sources)
    if query.get("run") and source == "blue":
        body += '<h2>실행 ID <em>' + esc(query["run"]) + '</em></h2>'
    if source == "harness":
        items = history.agents(needle, offset, PAGE_SIZE + 1)
        records = [[esc(harness_history.timestamp(r["started"])), esc(r["role"]), esc(r["engine"]), tag(r["state"]),
                    log_text(r["objective"]), anchor("/task", r["task"], task_title(r["title"]))] for r in items[:PAGE_SIZE]]
        headers = ["실행 시각", "역할", "실행기", "상태", "담당 업무", "작업"]
    else:
        # Translate common UI search terms back to their stored identifiers.
        terms = {**activity.AGENTS, **activity.SKILLS, **activity.RUNTIMES}
        needle = next((key for key, value in terms.items() if value.casefold() == needle.casefold()), needle)
        items = worker_rows(db, needle, offset, run_id=query.get("run"))
        records = []
        for run_id, stamp, w in items[:PAGE_SIZE]:
            role, skill, runtime = w.get("role"), w.get("skill"), w.get("runtime")
            location = w.get("location") or {}
            records.append([esc(stamp), esc(activity.AGENTS.get(role, role) or "세션"),
                            esc(activity.SKILLS.get(skill, skill) or "—"), esc(activity.RUNTIMES.get(runtime, runtime) or "—"),
                            esc(w.get("state") or "—"), log_text(w.get("detail")),
                            esc(workers.KINDS.get(w.get("kind"), "워커")) + "<small>" + esc(w.get("worker", "")) + "</small>",
                            esc(location.get("branch") or "—"), anchor("/run", run_id, run_id)])
        headers = ["기록 시각", "역할", "스킬", "실행기", "이벤트", "작업 내용", "워커", "브랜치", "실행 ID"]
    body += '<section class="panel">' + table(headers, records, "표시할 에이전트 기록이 없습니다.")
    return page(root, "에이전트 로그", body + pager("/agents", query, number, len(items) > PAGE_SIZE) + "</section>", "/agents")


def mcp_view(root, db, history, query, number):
    body = heading("MCP 연결")
    clients = [[tag("connected" if r["connected"] else "offline"), esc(r["client"]),
                esc(Path(r["path"]).relative_to(root)), esc(harness_history.timestamp(r["seen"])),
                esc(harness_history.timestamp(r["last_call"]) or "—")] for r in history.clients()]
    body += '<h2>하네스 클라이언트 <em>45초 이내 생존 신호 기준</em></h2><section class="panel">'
    body += table(["연결 상태", "클라이언트", "프로젝트", "최근 신호", "최근 호출"], clients,
                  "이 워크스페이스에서 관측한 하네스 MCP 클라이언트가 없습니다.") + "</section>"
    source = query.get("source", "blue")
    tabs = ('<div class="tabs"><a href="/mcp?source=blue"' + (' aria-current="page"' if source == "blue" else "") +
            '>Blue Harness 호출</a><a href="/mcp?source=harness"' +
            (' aria-current="page"' if source == "harness" else "") + '>로컬 하네스 관측</a></div>')
    offset = (number - 1) * PAGE_SIZE
    if source == "harness":
        items = history.servers(offset, PAGE_SIZE + 1)
        records = [[esc(harness_history.timestamp(r["observed"])), esc(r["server"]), esc(r["tool"] or "—"),
                    esc(r["engine"]), esc(r["status"]), anchor("/task", r["id"], task_title(r["title"]))] for r in items[:PAGE_SIZE]]
    else:
        items = worker_rows(db, "", offset, mcp=True)
        records = [[esc(stamp), esc(w["server"]), esc(w["tool_name"]), esc(w.get("runtime") or "—"),
                    "호출 요청", anchor("/run", run, run)] for run, stamp, w in items[:PAGE_SIZE]]
    body += '<h2>서버 · 도구 사용 이력</h2><section class="panel">' + tabs
    body += table(["최근 관측", "서버", "도구", "실행기", "관측 결과", "작업"], records, "기록된 MCP 도구 활동이 없습니다.")
    return page(root, "MCP 연결", body + pager("/mcp", query, number, len(items) > PAGE_SIZE) + "</section>", "/mcp")


def harness_task(root, history, key, number):
    tasks = history.tasks(key)
    if not tasks:
        raise KeyError(key)
    task = tasks[0]
    title = task_title(task["title"])
    body = heading(title) + request_section(task["title"], title) + '<section class="panel">' + table(
        ["작업 ID", "상태", "단계", "실행기", "프로젝트", "최근 변경"],
        [[esc(key), tag(task["status"]), esc(task["stage"]), esc(task["engine"]), esc(Path(task["path"]).relative_to(root)),
          esc(harness_history.timestamp(task["updated"]))]], "") + "</section>"
    offset = (number - 1) * PAGE_SIZE
    agents = history.agents("", offset, PAGE_SIZE + 1, key)
    events = history.events(key, offset, PAGE_SIZE + 1)
    body += '<h2>에이전트 실행</h2><section class="panel">' + table(["시작", "종료", "역할", "실행기", "상태", "담당 업무"],
            [[esc(harness_history.timestamp(r["started"])), esc(harness_history.timestamp(r["ended"]) or "—"),
              esc(r["role"]), esc(r["engine"]), tag(r["state"]), log_text(r["objective"])] for r in agents[:PAGE_SIZE]],
            "표시할 에이전트 실행이 없습니다.") + '</section><h2>작업 이벤트</h2><section class="panel">'
    body += table(["기록 시각", "유형", "내용"], [[esc(harness_history.timestamp(r["at"])), esc(r["kind"]), log_text(r["detail"])]
            for r in events[:PAGE_SIZE]], "표시할 작업 이벤트가 없습니다.")
    return page(root, title, body + pager("/task", {"id": key}, number, max(len(agents), len(events)) > PAGE_SIZE) + "</section>")


def sources_view(root, db, history, error):
    local = harness_history.database_path()
    if error:
        local_status = "조회 오류"
    elif history.db is None:
        local_status = "DB 없음"
    elif "projects" not in history.tables:
        local_status = "미지원 스키마"
    else:
        local_status = "읽기 전용"
    records = [
        ["Blue Harness", "읽기 전용" if db else "DB 없음",
         esc(workspace.state_dir(root) / "runtime/workflows.sqlite3"), "이 워크스페이스의 Run · 워커 이벤트"],
        ["로컬 하네스", local_status, esc(local), "현재 폴더와 하위 등록 프로젝트의 작업 · 에이전트 · MCP"],
    ]
    body = heading("데이터 원본") + '<section class="panel">' + table(
        ["출처", "조회 상태", "SQLite 파일", "조회 범위"], records, "") + "</section>"
    projects = history.select([], "SELECT id,path FROM scoped ORDER BY path")
    body += '<h2>로컬 하네스 등록 프로젝트</h2><section class="panel">' + table(
        ["프로젝트 ID", "등록 경로"], [[esc(r["id"]), esc(r["path"])] for r in projects],
        "이 경로에 등록된 로컬 하네스 프로젝트가 없습니다.") + "</section>"
    return page(root, "데이터 원본", body, "/sources")


def handler(root):
    runtime = workspace.state_dir(root) / "runtime"
    dbpath = runtime / "workflows.sqlite3"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send(self, data, mime, filename=None):
            raw = data.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            if filename:
                self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.headers.get("Host") not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                self.send_error(403)
                return
            url = urlsplit(self.path)
            key = parse_qs(url.query).get("id", [""])[0]
            try:
                if url.path == "/dashboard.css":
                    return self.send(STYLE.read_text(encoding="utf-8"), "text/css")
                if runtime.is_symlink() or dbpath.is_symlink():
                    return self.send_error(403)
                if url.path == "/archive":
                    path = runtime / "journals" / key
                    if (Path(key).name != key or not key.endswith(".md") or path.parent.is_symlink()
                            or path.is_symlink() or not path.is_file()):
                        return self.send_error(404)
                    content = '<a class="crumb" href="/history">← 실행 목록</a><section class="panel"><pre>' + esc(path.read_text(encoding="utf-8")) + '</pre></section>'
                    return self.send(page(root, key, content), "text/html")
                query = {k: v[0] for k, v in parse_qs(url.query).items() if k in {"q", "source", "state", "page", "live", "run"}}
                number = min(10000000, max(1, int(query.pop("page", "1"))))
                with ExitStack() as stack:
                    db = (stack.enter_context(closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)))
                          if dbpath.is_file() else None)
                    if url.path in {"/", "/active", "/history", "/agents", "/mcp", "/task", "/sources"}:
                        error = ""
                        try:
                            local = stack.enter_context(harness_history.open_database())
                            history = harness_history.History(local, root)
                        except (OSError, sqlite3.Error):
                            history = harness_history.History(None, root)
                            error = "로컬 하네스 DB를 읽을 수 없습니다."
                        if url.path == "/agents":
                            view = agents(root, db, history, query, number)
                        elif url.path == "/mcp":
                            view = mcp_view(root, db, history, query, number)
                        elif url.path == "/sources":
                            view = sources_view(root, db, history, error)
                        elif url.path == "/task":
                            view = harness_task(root, history, key, number)
                        else:
                            rows = workspace_rows(root, db, runtime, history)
                            legacy_search = url.path == "/" and any(k in query for k in ("q", "state", "source"))
                            if url.path == "/history" or legacy_search:
                                view = index(root, rows, query, number)
                            else:
                                view = overview(root, db, history, rows, query)
                        if error and url.path != "/sources":
                            view = view.replace("<main>", '<main><p role="status">' + error + '</p>', 1)
                        return self.send(view, "text/html")
                    if not db or url.path not in {"/run", "/journal"}:
                        return self.send_error(404)
                    run, events = activity.journal_snapshot(db, root, key, None)
                    current_state(runtime, run)
                    if url.path == "/journal":
                        buffer = io.StringIO()
                        activity.write_journal(key, run, events, buffer, compact=True)
                        return self.send(buffer.getvalue(), "text/markdown", activity.document_path(runtime, key).name)
                    return self.send(detail(root, key, run, events), "text/html")
            except KeyError:
                self.send_error(404)
            except ValueError:
                self.send_error(404)
            except (sqlite3.Error, OSError):
                self.send_error(503, "Workspace history unavailable")

    return Handler


def serve(root, port):
    if not 0 <= port <= 65535:
        raise ValueError("포트는 0부터 65535 사이의 정수여야 합니다.")
    with ThreadingHTTPServer(("127.0.0.1", port), handler(root)) as server:
        print(f"Blue Harness 대시보드 · http://127.0.0.1:{server.server_port}/ · {root} · 종료 Ctrl-C", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
