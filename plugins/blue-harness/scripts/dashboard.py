"""워크스페이스 실행 이력과 플러그인 구성요소를 로컬 대시보드에 표시한다."""
from contextlib import closing, ExitStack
from datetime import datetime
from functools import lru_cache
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
import runtime_layout
import health
import workspace
import harness_history
import reports
import monitor
import profile_korean
import profiles
import workers
import rules
import workflow
import style_guide
import team_design
import task_folders
import design_followups
import ui_review

STYLE = Path(__file__).with_name("dashboard.css")
PICKER_SCRIPT = Path(__file__).with_name("run-picker.js")
STATES = {"ready": "준비", "started": "진행 중", "running": "진행 중", "completed": "완료",
          "waiting": "작업 대기", "failed": "실패", "interrupted": "중단",
          "cancelled": "취소", "recorded": "기록됨"}


def esc(text):
    return html.escape(str(text), quote=True)


def display_path(root, path):
    path = Path(path)
    return path.relative_to(root) if root in path.parents or path == root else path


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
       ("/agents", "에이전트 로그", "agents"), ("/reports", "작업 보고서", "tasks"), ("/ui-reviews", "화면 시안", "tasks"), ("/style-guides", "스타일 가이드", "tasks"), ("/knowledge", "에이전트 회고·안티패턴", "history"), ("/mcp", "MCP 연결", "mcp"), ("/sources", "데이터 원본", "database"),
       ("/health", "하네스 정기점검", "check"), ("/catalog", "하네스 구성요소", "nodes"))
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


PROFILE_MENUS = {
    "guides": "폴더 지침·규칙", "agents": "에이전트·스킬 정의", "hooks": "프로젝트 훅",
    "issues": "GitHub 이슈·라벨", "automation": "CI·PR 규칙"
}
PROFILE_TITLES = {**PROFILE_MENUS, "projects": "프로젝트 목록", "policies": "정책 원본·후보", "documents": "팀 문서"}


@lru_cache(maxsize=4)
def load_profile(path, revision):
    data = workspace.read_object(path)
    records = list(data.get("inventory", {}).get("records", []))
    for project in data.get("projects", []):
        records.append(dict(group="projects", kind=", ".join(project.get("roles", [])) or "프로젝트",
                            path=project["path"], project=project["path"], scope=", ".join(project.get("technologies", [])),
                            summary=project.get("description", "")))
    return records


def profile_rows(root):
    path = workspace.state_dir(root) / workspace.INDEX
    if path.is_symlink() or not path.is_file():
        return []
    stat = path.stat()
    rows = load_profile(path, (stat.st_ino, stat.st_mtime_ns, stat.st_size))
    if profiles.current():
        rows = [row for row in rows if profiles.owns_path(root / row["path"])]
    return rows


CATALOG_GROUPS = {"agents": "에이전트", "skills": "스킬", "workflows": "워크플로우", "hooks": "훅", "scripts": "스크립트"}
HOOK_LABELS = {"SessionStart": ("세션 시작", "새 세션에 플러그인의 공통 개발 지침을 전달한다."),
               "SubagentStart": ("서브에이전트 시작", "새로 실행된 서브에이전트를 작업 이력에 연결한다."),
               "PreToolUse": ("도구 호출 전", "워커가 호출하는 도구 이름을 활동 기록에 남긴다."),
               "SubagentStop": ("서브에이전트 종료", "서브에이전트의 종료를 실행 이력에 기록한다.")}


def catalog_steps(steps):
    items = []
    for step in steps:
        title = activity.STEPS.get(step["id"], step["id"])
        if "when" in step or "unless" in step:
            title += " (조건부)"
        role = step.get("agent")
        skill = step.get("skill")
        if role:
            owner = activity.AGENTS.get(role, role) + " 에이전트"
            if skill:
                owner += " · " + activity.SKILLS.get(skill, skill) + " 스킬"
        else:
            owner = "사용자 승인" if "approval" in step else "자동 처리"
        items.append("<li><strong>" + esc(title) + "</strong> · " + esc(owner)
                     + "<small>" + esc(step.get("task") or step.get("approval", "")) + "</small></li>")
    return (f'<details class="catalog-detail"><summary>단계 {len(steps)}개 보기</summary><ol>'
            + "".join(items) + "</ol></details>")


def catalog_view(root, group, search):
    label = CATALOG_GROUPS[group]
    package = workflow.PLUGIN
    rows = []
    needle = search.strip().casefold()

    def add(key, name, description, details):
        if any(needle in text.casefold() for text in (name, key, description)):
            rows.append(["<strong>" + esc(name) + "</strong><small>" + esc(key) + "</small>",
                         esc(description), details])

    if group in {"agents", "skills", "workflows"}:
        flows = {key: workflow.steps(key) for key in workflow.NAMES}
        if group == "workflows":
            for key, steps in flows.items():
                spec = workspace.read_object(workflow.DEFINITIONS / (key + ".json"))
                add(key, activity.WORKFLOWS.get(key, key), spec.get("description", ""), catalog_steps(steps))
        else:
            agents = group == "agents"
            names = activity.AGENTS if agents else activity.SKILLS
            field = "agent" if agents else "skill"
            for key in (rules.ROLES if agents else rules.SKILLS):
                path = package / group / (key + ".md" if agents else key + "/SKILL.md")
                description, _ = rules.markdown_definition(path)
                used = [activity.WORKFLOWS.get(flow, flow) for flow, steps in flows.items()
                        if any(s.get(field) == key for s in steps)]
                usage = " · ".join(used) if used else "직접 호출"
                if agents and key == "router":
                    usage = "자동 분류 또는 직접 호출"
                add(key, names.get(key, key) + (" 에이전트" if agents else ""), description, esc(usage))
    elif group == "hooks":
        hooks = workspace.read_object(package / "hooks/hooks.json")["hooks"]
        for key, groups in hooks.items():
            name, description = HOOK_LABELS.get(key, (key, "호스트 이벤트에 등록된 명령을 실행한다."))
            commands = [hook["command"] for handler in groups for hook in handler["hooks"] if "command" in hook]
            add(key, name, description, "<code>" + esc(" · ".join(commands)) + "</code>")
    else:
        for path in sorted((package / "scripts").iterdir()):
            if path.suffix not in {".py", ".js"} or not path.is_file():
                continue
            with path.open(encoding="utf-8") as source:
                first = source.readline().strip()
            description = first.strip('"') if path.suffix == ".py" else first.lstrip("/ ")
            add(path.relative_to(package).as_posix(), path.name, description, esc(path.suffix[1:].upper()))

    tabs = []
    for key, title in CATALOG_GROUPS.items():
        current = ' aria-current="page"' if key == group else ""
        tabs.append(f'<a href="/catalog?group={key}"{current}>{title}</a>')
    controls = ('<form class="filters"><input type="hidden" name="group" value="' + esc(group)
                + '"><label>이름·설명 검색<input type="search" name="q" value="' + esc(search)
                + '"></label><button>조회</button></form>')
    last_column = {"workflows": "실행 순서", "hooks": "호출 명령", "scripts": "형식"}.get(group, "사용하는 흐름")
    body = (heading("하네스 구성요소") + '<div class="tabs catalog-tabs">' + "".join(tabs) + "</div>" + controls
            + f'<h2>{label} <em>{len(rows)}개</em></h2><section class="panel">'
            + table(["이름", "하는 일", last_column], rows, "검색 결과가 없습니다.") + "</section>")
    return page(root, "하네스 구성요소", body, "/catalog")


def profile_view(root, group, query, number):
    records = [r for r in profile_rows(root) if r["group"] == group]
    if not records:
        raise KeyError(group)
    projects = sorted({r["project"] for r in records})
    needle = query.get("q", "").casefold().strip()
    scope_input = query.get("scope", "").strip() if group == "guides" else ""
    scope = Path(scope_input)
    if scope_input:
        records = [r for r in records if not scope.is_absolute() and ".." not in scope.parts
                   and (scope == Path(r["scope"]) or Path(r["scope"]) in scope.parents)]
    scope_field = ('<label>적용 폴더<input name="scope" placeholder="워크스페이스 상대 경로" value="'
                   + esc(scope_input) + '"></label>') if group == "guides" else ""
    localized = group in {"agents", "hooks", "issues"}
    if localized:
        records = [row for record in records for row in profile_korean.display_rows(record)]
    records = [r for r in records if (not query.get("project") or r["project"] == query["project"])
               and any(needle in str(r.get(k, "")).casefold() for k in
                       ("kind", "project", "path", "scope", "title", "explanation", "source", "summary"))]
    path = "/profile/" + group
    options = ['<option value="">전체 프로젝트</option>'] + [
        '<option value="' + esc(k) + '"' + (' selected' if query.get("project") == k else '') + '>' + esc(k) + '</option>' for k in projects]
    body = heading(PROFILE_TITLES[group]) + ('<form class="filters"><label>프로젝트<select name="project">'
            + "".join(options) + '</select></label>' + scope_field + '<label>경로·내용 검색<input type="search" name="q" value="'
            + esc(query.get("q", "")) + '"></label><button>조회</button></form>')
    offset = (number-1)*PAGE_SIZE
    visible = records[offset:offset+PAGE_SIZE]
    if localized:
        headers = ["이름", "종류", "설명", "프로젝트", "범위·저장소"]
        rows = []
        for r in visible:
            source = r.get("source", r["path"])
            name = "<strong>" + esc(r["title"]) + "</strong>"
            if source != r["title"]:
                name += "<small>" + esc(source) + "</small>"
            rows.append([name, esc(r["kind"]), log_text(r["explanation"]), esc(r["project"]), esc(r["scope"])])
    else:
        headers = ["프로젝트", "종류", "출처·항목", "범위·저장소" if group != "projects" else "기술", "요약"]
        rows = [[esc(r["project"]), esc(r["kind"]), esc(r["path"]), esc(r["scope"]), log_text(r["summary"])] for r in visible]
    body += f'<h2>조회 결과 <em>{len(records)}건</em></h2><section class="panel profile-results">' + table(
        headers, rows, "검색 결과가 없습니다.")
    return page(root, PROFILE_TITLES[group], body + pager(path, query, number, offset+PAGE_SIZE<len(records))+"</section>", path)


def page(root, title, body, section="/history", refresh=False):
    nav = []
    groups = {r["group"] for r in profile_rows(root)}
    menus = list(NAV)
    profile_menus = [("/profile/"+key, value, "history") for key,value in PROFILE_MENUS.items() if key in groups]
    menus[3:3] = profile_menus
    for path, label, icon in menus:
        if profile_menus and path == profile_menus[0][0]:
            nav.append('<span class="nav-group">프로젝트 구성</span>')
        if path in {"/active", "/mcp"}:
            group = "워크스페이스" if path == "/active" else "시스템"
            nav.append(f'<span class="nav-group">{group}</span>')
        active = ' aria-current="page"' if section == path else ""
        svg = '<svg viewBox="0 0 20 20" aria-hidden="true">' + ICONS[icon] + '</svg>'
        nav.append(f'<a href="{path}"{active}>{svg}{label}</a>')
    section_name = dict((p, name) for p, name, _ in menus).get(section, title)
    return ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            + ('<noscript><meta http-equiv="refresh" content="15"></noscript>' if refresh else '')
            + ('<script defer src="/run-picker.js"' + (' data-refresh="15"' if refresh else '') + '></script>'
               if section == "/active" else '') +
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
    field = select("field", [("", "통합 검색"), ("issue", "담당 이슈"), ("linked", "연결 이슈"),
                             ("title", "작업명")], "검색 기준") if path == "/history" else ""
    placeholder = "검색어 입력" if field else "작업명 또는 키워드"
    search = '<label>검색어<input type="search" name="q" placeholder="' + placeholder + '" value="' + esc(query.get("q", "")) + '"></label>'
    return ('<form class="filters" method="get" action="' + path + '">' + keep +
            (select("state", states, "작업 상태") if states else "") +
            (select("source", sources, "기록 출처") if sources else "") + field + search +
            '<button type="submit">조회</button><a class="button" href="' + path + '">초기화</a></form>')


def metadata(run_id, run, external, last):
    source = "Orca" if run_id.startswith("orca:") else ("Blue Harness" if run else "CLI 세션")
    state = (run or {}).get("state", "recorded")
    task = ((run or {}).get("policy_return") or run or {}).get("task")
    state = activity.waiting_label(run) or state
    if external:
        state, task = external["state"], external["task"]
    flow = (run or {}).get("workflow")
    return dict(id=run_id, task=task or run_id, source=source, state=state,
                flow=activity.WORKFLOWS.get(flow, flow) or "", project=(run or {}).get("project", ""), time=local_time(last.partition("]")[0].lstrip("[")))


def current_state(runtime, run):
    terminal_wait = run and run["state"] == "waiting" and run.get("question_shown") == "terminal"
    if run and (terminal_wait or run["state"] in {"running", "ready"}):
        lock = runtime_layout.lock_path(runtime, "run:" + run["id"])
        try:
            with lock.open("rb") as guard:
                fcntl.flock(guard, fcntl.LOCK_SH | fcntl.LOCK_NB)
            if terminal_wait:
                run.pop("question_shown", None)
            else:
                run["state"] = "interrupted"
        except FileNotFoundError:
            if terminal_wait:
                run.pop("question_shown", None)
            else:
                run["state"] = "interrupted"
        except BlockingIOError:
            pass
    return run


def catalog(db, runtime):
    rows = []
    names = set()
    if db:
        stored_issues = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='run_issues'").fetchone():
            stored_issues = {key: (repo.casefold(), str(number)) for key, repo, number in
                             db.execute("SELECT run,repository,number FROM run_issues")}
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
            row["issue"] = stored_issues.get(run_id)
            if run and not row["issue"]:
                # Older snapshots already have an authoritative assignment URL or publication receipt.
                row["issue"] = issue_filter(run.get("work_issue") or (run.get("issue") or {}).get("url") or "")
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


ACTIVE = {"question_pending", "rework_check", "approval_required", "running", "started", "ready", "waiting", "queued", "paused", "awaiting_plan", "awaiting_review",
          "awaiting_inputs", "question", "pausing", "project_pausing", "cancelling", "blocked"}
STATES.update(question_pending="질문 전달 대기", approval_answered="승인 후 재개", approval_required="사람 승인 요청", decision="결정 필요", auto_rework="자동 재작업", rework_check="재작업 확인 대기", rework="수정 요청", ended="실행 종료", done="완료", queued="배정 대기", awaiting_plan="계획 검토 대기", awaiting_review="리뷰 대기",
              connected="연결됨", offline="연결 종료 · 신호 없음", paused="일시 중지", blocked="차단", awaiting_inputs="입력 대기", question="결정 대기")


def workspace_rows(root, db, runtime, history):
    rows = catalog(db, runtime)
    for task in history.tasks():
        issue = issue_filter(task["source"] or "")
        if issue and not issue[0] and task["repo"]:
            issue = (task["repo"].casefold(), issue[1])
        rows.append(dict(issue=issue, id=task["id"], task=task["title"], source="로컬 하네스", external=True,
                         state=task["status"], flow=task["stage"], project=display_path(root, task["path"]),
                         time=harness_history.timestamp(task["updated"])))
    return sorted(rows, key=lambda r: r["time"], reverse=True)


def issue_filter(query):
    """Recognize exact issue numbers, repository shorthands and GitHub issue links."""
    repo = r"([\w.-]+/[\w.-]+)"
    link = re.fullmatch(r"https://github\.com/" + repo + r"/issues/([1-9][0-9]*)/?(?:[?#][^\s]*)?", query, re.I)
    short = re.fullmatch(r"(?:" + repo + r"#|#?)([1-9][0-9]*)", query)
    match = link or short
    if not match:
        return None
    repository, number = match.groups()
    return (repository or "").casefold(), number


def linked_matches(db, issue):
    if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='issue_links'").fetchone():
        return {}
    matches = {}
    for origin, relation, target in db.execute("SELECT origin,relation,target FROM issue_links"):
        for reference, other, direction in ((origin, target, "하위 이슈"), (target, origin, "상위 이슈")):
            repo, number = reference.split("#")
            if issue[1] == number and (not issue[0] or issue[0] == repo):
                label = "관련 이슈" if relation == "related" else direction
                matches.setdefault(tuple(other.split("#")), []).append(reference + "의 " + label)
    return matches


def index(root, rows, query, number, db):
    path = "/history"
    states = [("", "전체 상태")] + [(v, STATES.get(v, v)) for v in sorted({r["state"] for r in rows})]
    sources = [("", "전체 출처")] + [(v, v) for v in sorted({r["source"] for r in rows})]
    search = query.get("q", "").strip().casefold()
    issue = issue_filter(search)
    field = query.get("field", "")
    matches = {}
    if search and field == "linked":
        matches = linked_matches(db, issue) if issue else {}
        rows = [r for r in rows if r.get("issue") in matches]
        search = ""
    elif search and field == "title":
        rows = [r for r in rows if search in task_title(r["task"]).casefold()]
        search = ""
    elif search and field == "issue" and not issue:
        rows = []
    elif issue:
        repo, issue_number = issue
        rows = [r for r in rows if r.get("issue") and r["issue"][1] == issue_number
                and (not repo or r["issue"][0] == repo)]
        search = ""
    rows = [r for r in rows if (not query.get("state") or r["state"] == query["state"]) and
            (not query.get("source") or r["source"] == query["source"]) and
            search in " ".join(str(r.get(k, "")) for k in ("id", "task", "flow", "project")).casefold()]
    start = (number - 1) * PAGE_SIZE
    records = []
    for row in rows[start:start + PAGE_SIZE]:
        target = "/task" if row.get("external") else ("/archive" if row.get("archive") else "/run")
        issue_cell = "#" + esc(row["issue"][1]) if row.get("issue") else "—"
        task_cell = anchor(target, row["id"], task_title(row["task"]))
        if matches:
            task_cell += '<small>' + esc(" · ".join(matches[row["issue"]])) + '</small>'
        records.append([tag(row["state"]), issue_cell, task_cell, esc(row["source"]),
                        esc(row["flow"] or "—"), esc(row.get("role") or "—"), esc(row.get("project") or "—"), esc(row["time"])])
    title = "작업 이력"
    body = heading(title) + search_form(path, query, states, sources) + f'<h2>조회 결과 <em>{len(rows):,}건</em></h2>'
    empty = "조건에 맞는 작업이 없습니다." if any(query.get(k) for k in ("q", "state", "source")) else "아직 실행 기록이 없습니다."
    body += '<section class="panel work-history">' + table(["상태", "담당 이슈", "작업명", "조정자", "워크플로우 · 단계", "최근 역할", "프로젝트", "최근 활동"], records, empty)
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
        return '<li>' + node_card(worker_label(w), w.get("outcome", w["state"]), subtitle or w["id"], "worker", "#" + worker_anchor(key)) + descendants(key) + '</li>'

    def descendants(key):
        keys = children.get(key, [])
        return '<ul>' + ''.join(branch(child) for child in keys) + '</ul>' if keys else ''

    owner = selected["source"]
    title = owner + " 오케스트레이터" if owner != "CLI 세션" else owner
    root_card = node_card(title, selected["state"], selected["id"], "coordinator",
                          href("/task" if selected.get("external") else "/run", selected["id"]))
    return ('<div class="map-scroll" tabindex="0" aria-label="에이전트 배정 그래프"><ul class="map-tree"><li>'
            + root_card + descendants("") + '</li></ul></div>')


ATTENTION = {"question_pending": "결정할 내용", "approval_answered": "요청 사유", "approval_required": "승인 요청 사유", "auto_rework": "자동 재작업 사유", "rework_check": "확인 사유", "blocked": "차단 사유", "decision": "필요한 결정", "rework": "수정 요청"}


def worker_outcomes(run, by_id, events=()):
    times = [line[1:line.index("]")] for line in events if line.partition(" | ")[2].startswith(("오케스트레이터 재개", "사용자 정책 결정 승인"))]
    if len(times) != sum(item.get("status") == "user" for item in run.get("history", [])):
        times = []
    times = iter(times)
    previous = None
    for item in run.get("history", []):
        resumed_at = next(times, "") if item["status"] == "user" else ""
        worker = by_id.get(item.get("worker"))
        if worker and item["status"] in ATTENTION:
            worker["outcome"] = worker.get("transition", item["status"])
            if (activity.approval_prompt(run) and (run.get("current") or {}).get("worker") == item["worker"]):
                worker["outcome"] = activity.waiting_label(run)
            worker["report"] = item.get("summary", "")
            worker["reason"] = item.get("reason", "")
            previous = worker if worker["outcome"] in {"blocked", "decision", "question_pending", "approval_required", "rework_check"} else None
        elif previous and item["status"] == "user" and item.get("step") == previous.get("step"):
            previous["resumed"] = item.get("summary", "")
            previous["resumed_at"] = resumed_at
            previous["approved"] = item.get("approved") is True
            if previous["approved"]:
                previous["outcome"] = "approval_answered"
            previous = None
        else:
            previous = None


def outcome_note(w):
    outcome = w.get("outcome")
    if not outcome:
        return ""
    report = w.get("report") or w["detail"]
    reason = w.get("reason")
    if not reason and outcome in {"auto_rework", "rework_check", "rework", "approval_answered", "question_pending"}:
        findings = []
        for line in report.splitlines():
            cells = [v.strip() for v in line.strip().strip("|").split("|")]
            match = re.match(r"(R-\d+)\b", cells[0], re.I)
            if match and len(cells) >= 3:
                findings.append(match[1] + " · " + cells[2].replace("`", ""))
        reason = " / ".join(findings)
    if not reason:
        # Older reports contain only free text. Quote an actual failure sentence when available.
        sentences = re.split(r"(?<=[.!?])\s+|\n+", report)
        reason = next((line for line in sentences if outcome == "blocked" and
                       re.search(r"EPERM|EACCES|permission denied|권한 부족|권한이 없", line, re.I)),
                      next((line for line in sentences if line.strip()), "사유 기록 없음"))
    note = f'<div class="outcome-note"><b>{ATTENTION[outcome]}</b> {esc(reason)}</div>'
    if w.get("resumed"):
        note += '<details class="log-note"><summary>재개됨 · 재개 근거</summary><pre>' + esc(w["resumed"]) + '</pre></details>'
    if report and report != reason:
        note += '<details class="log-note"><summary>보고 원문</summary><pre>' + esc(report) + '</pre></details>'
    return note


def stage_timeline(run, by_id):
    """Show dispatch timestamps and the dependencies confirmed for this run."""
    attempts = sorted((w for w in by_id.values() if w.get("run_id") == run["id"]),
                      key=lambda w: w["start_position"])
    if not attempts:
        return ""
    results = {h["worker"]: h["status"] for h in run["history"] if h.get("worker")}
    items = []
    for index, worker in enumerate(attempts):
        previous = attempts[index - 1] if index else None
        handoff = ""
        if (previous and previous.get("finish_position", worker["start_position"]) < worker["start_position"]
                and previous["workflow"] == worker["workflow"]):
            outcome = results.get(previous["id"])
            if (worker["role"] == "reviewer" and worker["skill"] == "code-review"
                    and previous["step"] == "implement" and outcome == "ok"):
                handoff = f"검토 대상 · {index}번 구현 결과"
            elif worker["step"] == "implement" and outcome == "rework":
                handoff = f"{index}번 {worker_label(previous)}의 수정 요청 반영"
            elif worker["step"] == previous["step"] and outcome in {"blocked", "decision"}:
                handoff = f"{index}번 단계 재개"
        state = worker.get("outcome", worker["state"])
        started = local_time(worker["started"])
        finished = local_time(worker.get("finished", ""))
        timing = started
        if finished:
            timing += " → " + (finished[11:] if started[:10] == finished[:10] else finished)
        label = activity.STEPS.get(worker["step"], worker["step"]) or worker_label(worker)
        items.append(f'<li><span class="attempt-no">{index + 1}</span><div>'
                     f'<strong>{esc(label)}</strong> {tag(state)}'
                     + (f'<p>{esc(handoff)}</p>' if handoff else '')
                     + f'<small>{esc(timing)}</small>' + outcome_note(worker) + '</div></li>')
    scope = " · ".join(activity.AGENTS.get(r, r) for r in run.get("implementation_roles", []))
    prefix = "<p>담당 범위 · " + esc(scope) + "</p>" if scope else ""
    batch = run.get("parallel")
    if batch:
        lanes = []
        for lane, task in batch["tasks"].items():
            role = task.get("role", lane)
            worker = by_id.get(batch["jobs"].get(lane), {})
            gate = "화면 승인 후" if role != "backend" and run["flags"].get("ui_review") else "계약 확정 후"
            lanes.append(esc(gate + " → " + activity.AGENTS[role] + " · " + task["task"]) + " " + tag(worker.get("state", "waiting")))
        prefix += "<p>" + "<br>".join(lanes) + "<br>전체 합류 → 변경분 리뷰 → 품질 검증</p>"
    return prefix + '<ol class="stage-timeline">' + "".join(items) + '</ol>'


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


def run_workers(root, db, history, row):
    run = None
    if row.get("external"):
        by_id = monitor.local_workers(history, row["id"])
    else:
        run, events = activity.journal_snapshot(db, root, row["id"], None)
        by_id = monitor.blue_workers(events)
    if run:
        worker_outcomes(run, by_id, events)
        current_worker = (run.get("current") or {}).get("worker")
        for w in by_id.values():
            if w["kind"] == "cli" and w["id"] != current_worker and w["state"] == "waiting":
                w["state"] = "ended"
    if row["state"] not in ACTIVE:
        for w in by_id.values():
            if w["state"] in {"waiting", "running"}:
                w["state"] = "ended"
    return run, by_id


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
    run = None
    reason = ""
    upcoming = []
    if selected:
        run, by_id = run_workers(root, db, history, selected)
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
                    batch = run.get("parallel")
                    if step["id"] == "implement" and batch and not batch.get("joined"):
                        upcoming.extend(dict(step, agent=task.get("role", lane), id="implement-"+lane)
                                        for lane, task in batch["tasks"].items() if lane not in batch["jobs"])
                    elif step.get("agent"):
                        upcoming.append(step)
                if stage.get("resource"):
                    reason = "공용 QA 환경 · " + stage["resource"]
    waiting = [w for w in by_id.values() if w["state"] == "waiting"]
    live = query.get("live", "1") == "1"
    params = {"live": "0" if live else "1"}
    if selected:
        params["run"] = choice(selected)
    toggle = "/active?" + urlencode(params)
    body = ('<div class="monitor-heading"><div><h1>오케스트레이션</h1><p>현재 작업과 에이전트 배정 현황</p></div>'
            f'<a class="live-toggle" href="{esc(toggle)}" title="자동 갱신 전환">'
            f'<span class="pulse {"on" if live else ""}"></span>{"15초 자동 갱신" if live else "자동 갱신 꺼짐"}</a></div>')

    selected_running = sum(w["state"] == "running" for w in by_id.values())
    total_running = 0
    for row in current:
        if row is selected:
            total_running += selected_running
        else:
            _, others = run_workers(root, db, history, row)
            total_running += sum(w["state"] == "running" for w in others.values())
    metrics = [("현재 작업", len(current), "워크스페이스 전체", "nodes", "purple"),
               ("실행 중 에이전트", total_running, f"워크스페이스 전체 · 선택한 실행 {selected_running}개", "agents", "mint"),
               ("대기 에이전트", len(waiting), "선택한 실행", "wait", "amber"),
               ("완료 에이전트", sum(w["state"] == "completed" for w in by_id.values()), "선택한 실행", "check", "blue")]
    body += '<div class="metric-grid">' + ''.join(
        f'<section class="metric {color}"><div><span>{esc(label)}</span><i>{glyph(icon)}</i></div>'
        f'<strong>{count}</strong><small>{scope}</small></section>' for label, count, scope, icon, color in metrics) + '</div>'
    if choices:
        items = []
        for row in choices:
            url = "/active?" + urlencode({"run": choice(row), "live": int(live)})
            current_attr = ' aria-current="true"' if row is selected else ""
            items.append(f'<li><a href="{esc(url)}"{current_attr}><span class="choice-text">'
                         f'<strong>{esc(task_title(row["task"]))}</strong>'
                         f'<small>{esc(row["source"])} · {esc(row["id"])}</small></span>'
                         f'{tag(row["state"])}</a></li>')
        body += ('<div class="run-field"><span id="run-label">실행 선택</span>'
                 '<details class="run-picker"><summary aria-labelledby="run-label run-value">'
                 f'<strong id="run-value">{esc(task_title(selected["task"]))}</strong></summary>'
                 '<ul aria-label="실행 목록">' + "".join(items) + '</ul></details></div>')
    detail_link = ""
    if selected:
        detail_link = anchor("/task" if selected.get("external") else "/run", selected["id"], "실행 상세 ↗")
    task = task_title(selected["task"]) if selected else root.name
    timeline = stage_timeline(run, by_id) if run else ""
    diagram = '<div class="canvas">' + assignment_map(selected, by_id) + '</div>'
    if timeline:
        diagram = (timeline + '<details class="assignment-details"><summary>에이전트 배정 관계 보기</summary>'
                   + diagram + '</details>')
    panel_title = "단계 실행 순서" if timeline else "에이전트 배정 관계"
    body += (f'<div class="monitor-grid"><section class="module"><div class="module-head"><div><h2>{panel_title}</h2>'
             f'<small>{esc(task)}</small></div>{detail_link}</div>{diagram}</section>')
    current_id = ((run or {}).get("current") or {}).get("worker")
    pending = [(worker_label(w), w["detail"] or w["id"]) for w in waiting if w["id"] != current_id]
    if selected and (selected["state"] in ACTIVE - {"running", "started"} or reason.startswith("공용 QA 환경")):
        label = STATES.get(selected["state"], selected["state"])
        detail = activity.approval_prompt(run) or reason or label
        if not any(detail == text for _, text in pending):
            pending.insert(0, (label + " · " + task, detail))
    body += ('<section class="module queue"><div class="module-head"><h2>대기열</h2>'
             f'<span class="count">{len(pending)}</span></div>')
    if pending:
        body += '<ul>' + ''.join(f'<li><i>{glyph("wait")}</i><div><strong>{esc(label)}</strong>'
                                 f'<div>{log_text(detail)}</div></div></li>' for label, detail in pending) + '</ul>'
    else:
        body += '<div class="quiet">' + glyph("check") + '<strong>대기 항목 없음</strong></div>'
    resolved = [w for w in by_id.values() if w.get("resumed")]
    if resolved:
        body += '<details class="recent-waits"><summary>재개된 대기 기록 · ' + str(len(resolved)) + '건</summary>'
        for w in reversed(resolved):
            stamp = local_time(w.get("resumed_at", ""))
            how = "승인 후 재개" if w.get("approved") else "재개"
            body += f'<p>{esc(stamp)} · {esc(worker_label(w))} · {how}</p>' + log_text(w["resumed"])
        body += '</details>'
    if upcoming:
        body += '<div class="upcoming"><strong>배정 예정</strong><ol>' + ''.join(
            '<li>' + esc(activity.AGENTS.get(s["agent"], s["agent"])) + '<small>' +
            esc(activity.STEPS.get(s["id"], s["id"])) + '</small></li>' for s in upcoming) + '</ol></div>'
    body += '</section></div><section class="module roster"><div class="module-head"><h2>에이전트 현황</h2>'
    body += f'<span class="count">{len(by_id)}</span></div>'
    records = []
    for w in sorted(by_id.values(), key=lambda w: w["time"], reverse=True):
        role = f'<strong id="{worker_anchor(w["id"])}">' + esc(worker_label(w)) + '</strong><small>' + esc(w["id"]) + '</small>'
        records.append([role, tag(w.get("outcome", w["state"])), esc(activity.SKILLS.get(w["skill"], w["skill"]) or "—"),
                        esc(activity.RUNTIMES.get(w["runtime"], w["runtime"]) or "—"),
                        outcome_note(w) or log_text(w["detail"]), esc(local_time(w["time"]))])
    body += table(["에이전트", "보고 상태", "스킬", "실행기", "최근 활동 · 사유", "기록 시각"], records,
                  "선택한 실행에 배정된 에이전트 기록이 없습니다.") + '</section>'
    return page(root, "오케스트레이션", body, "/active", refresh=live)


def health_view(root, db):
    data = {"checked": None, "findings": [], "recent_prompt_sizes": [], "recent_run_signals": []}
    if db and db.execute("SELECT 1 FROM sqlite_master WHERE name='health_findings'").fetchone():
        data = health.report(db)
    rows = []
    for item in data["findings"]:
        detail = (f"<details><summary>{esc(item['kind'])}</summary><p>{esc(item['excerpt'])}</p>"
                  f"<p>{esc(item['reason'])}</p><p>{esc(item['suggestion'])}</p></details>")
        rows.append(["유지" if item["decision"] == "keep" else "미결", esc(item["path"]) + f":{item['line']}", detail])
    sizes = [[esc(activity.STEPS.get(m["step"], m["step"])), str(m["calls"]), f"{m['largest_prompt_bytes']:,}",
              f"{m['prior_bytes_sent']:,}", f"{m['prior_bytes_in_full_history']:,}"] for m in data["recent_prompt_sizes"]]
    signals = []
    for item in data["recent_run_signals"]:
        repeats = ", ".join(f"{activity.STEPS.get(step, step)} {count}회" for step, count in item["rework_counts"].items())
        signals.append([anchor("/run", item["run"], item["run"]), tag(item["state"]), esc(repeats), esc(item["reason"])])
    body = (heading("하네스 정기점검") + "<p>최근 전체 점검 · " + esc(local_time(data["checked"]) if data["checked"] else "기록 없음")
            + "</p>" + table(["상태", "지침 위치", "제안"], rows, "기록된 제안이 없습니다.")
            + "<h2>최근 워커 입력 <small>최대 100회 · 바이트</small></h2>"
            + table(["단계", "호출", "최대 프롬프트", "전달한 이력 합계", "원본 이력 합계"], sizes, "측정된 로컬 배정이 없습니다.")
            + "<h2>실패·반복 재작업 <small>최근 실행 20건</small></h2>"
            + table(["실행", "상태", "재작업 단계", "기록된 사유"], signals, "해당 실행이 없습니다."))
    return page(root, "하네스 정기점검", body, "/health")


def design_guides(root):
    index = workspace.state_dir(root) / workspace.INDEX
    projects = workspace.read_object(index)["projects"] if index.exists() else []
    rows = []
    for project in projects:
        if profiles.current() and not profiles.owns_path(root / project["path"]):
            continue
        folder = style_guide.directory(root, project["path"])
        if not (folder / "guide.md").is_file():
            continue
        files = []
        for name, label in (("guide.md", "개발자 규칙"), ("project.md", "프로젝트 설계 기준"), ("reference.md", "원본·공통 지침")):
            if (folder / name).exists():
                path = folder / name
                if path.is_symlink() or path.resolve() != path or not path.is_file():
                    continue
                files.append(f"<details><summary>{label}</summary><pre>{esc(path.read_text(encoding='utf-8'))}</pre></details>")
        rows.append([esc(project["path"]), "".join(files), esc(display_path(root, folder / "guide.md"))])
    body = heading("스타일 가이드") + table(["프로젝트", "규칙과 근거", "개발자 편집 경로"], rows,
                                         "init에서 화면 프로젝트를 분석하면 여기에 가이드가 표시됩니다.")
    return page(root, "스타일 가이드", body, "/style-guides")


def review_archive(root, db, query):
    rows = []
    archived = ui_review.archived(db, query)
    for r in archived:
        issue = f"{r['repository']}#{r['number']}" if r["number"] else "연결 이슈 없음"
        params = urlencode(dict(id=r["run"], version=r["version"]))
        link = f'<a class="link" href="/ui-board?{esc(params)}">비교서 열기</a>'
        review = r.get("validation")
        if review:
            checks = "".join(f"<li>{esc(state)} · {esc(note)}</li>" for state, note in review["checks"].items())
            refs = "".join(f"<li>{esc(ref['service'])} · {esc(ref['observation'])} · {esc(ref['source'])}</li>" for ref in review["comparisons"])
            fixes = "".join(f"<li>{esc(f['state'])} · {esc(f['problem'])} → {esc(f['fix'])}</li>" for f in review["findings"])
            link += f"<details><summary>독립 검증 결과</summary><ul>{checks}{refs}{fixes}</ul></details>"
        rows.append([esc(issue), anchor("/run", r["run"], r["run"]), esc(r["status"]), esc(r["version"][:12]), link])
    issues_by_run = {r["run"]: (f"{r['repository']}#{r['number']}" if r["number"] else "—") for r in archived}
    items = []
    for item in design_followups.rows(db):
        run = item["run"]
        if query and run not in issues_by_run:
            continue
        checked = item["observed"].get("checked")
        prior = item.get("prior_issue") or "—"
        match = re.fullmatch(r"https://github[.]com/([\w.-]+/[\w.-]+)/issues/([1-9][0-9]*)/?", prior)
        if match:
            prior = f"{match[1]}#{match[2]}"
        items.append([esc(item["status"]), anchor("/run", run, issues_by_run.get(run, run)), esc(item["change"]),
                      esc(item["prerequisite"]), esc(prior), esc(item["target"]), esc(local_time(checked) if checked else "점검 전")])
    body = (heading("화면 시안") + '<form class="filters"><label>담당 이슈<input name="q" type="search" '
            'placeholder="번호 또는 저장소#번호" value="' + esc(query) + '"></label><button>조회</button></form>'
            + f'<h2>아직 팀 시안에 반영할 내 변경 <em>{len(items)}건</em></h2>'
            + table(["상태", "내 이슈", "내 변경", "선행 변경", "선행 이슈", "팀 시안", "최근 점검"], items,
                    "이 범위에 미반영 변경이 없습니다.")
            + f'<h2>비교서 <em>{len(rows)}개</em></h2><section class="panel">'
            + table(["이슈", "실행", "승인 상태", "판 ID", "HTML"], rows, "저장된 화면 시안이 없습니다.") + '</section>')
    if db and db.execute("SELECT 1 FROM sqlite_master WHERE name='team_design_events'").fetchone():
        followups = []
        for entry in team_design.inbox(db):
            run, revision = entry["run"], entry["revision"]
            if query and run not in issues_by_run:
                continue
            proposal = entry.get("proposal")
            link = "—"
            if proposal:
                params = urlencode(dict(id=run, revision=revision))
                link = f'<a class="link" href="/team-preview?{esc(params)}">원본과 제안 비교</a>'
            followups.append([esc(issues_by_run.get(run, "—")), anchor("/run", run, run),
                              esc(entry["status"]), esc(entry.get("note") or "—"), link])
        body += '<h2>팀 시안 반영 이력</h2>' + table(["담당 이슈", "실행", "반영 상태", "검토 의견", "변경 제안"],
                                               followups, "이 범위의 팀 시안 변경 기록이 없습니다.")
    return page(root, "화면 시안", body, "/ui-reviews")


def detail(root, run_id, run, events, documents=()):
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
    folder = task_folders.directory(workspace.runtime_dir(root), run_id)
    if (folder / "README.md").is_file():
        body += f'<section class="panel"><h2>로컬 작업 폴더</h2><p><code>{esc(folder)}</code></p></section>'
    if documents:
        body += '<section class="panel"><h2>작업 보고서</h2>' + table(
            ["단계", "결과", "문서"], [[esc(activity.STEPS.get(step, step)), esc(state),
            anchor("/report", doc, "HTML 열기")] for doc, step, state in documents], "") + '</section>'
    if run and run.get("ui_preview"):
        params = urlencode(dict(id=run_id, version=run["ui_preview"]["version"]))
        body += f'<a class="button" href="/ui-board?{esc(params)}">화면 비교서 열기</a>'
    body += request_section(info["task"], title)
    if run and run.get("implementation_plan"):
        body += '<section class="panel"><h2>로컬 구현 계획</h2>' + table(
            ["순서", "구현 스텝", "검증 방법"], [[str(i), esc(v["task"]), esc(v["verify"])]
             for i,v in enumerate(run["implementation_plan"],1)], "") + "</section>"
    if links:
        anchors = [f'<a class="issue" href="{esc(url)}">{esc(label)}{" · 댓글" if "#issuecomment" in url else ""}</a>'
                   for url, label in links.items()]
        body += '<section class="related"><h2>관련 이슈</h2>' + " ".join(anchors) + '</section>'
    by_id = monitor.blue_workers(events)
    if run:
        worker_outcomes(run, by_id, events)
    timeline = stage_timeline(run, by_id) if run else ""
    if timeline:
        body += '<section class="panel"><h2>단계 실행 순서</h2>' + timeline + '</section>'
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
                            esc(workers.state_label(w.get("state") or "—")), log_text(w.get("detail")),
                            esc(workers.KINDS.get(w.get("kind"), "워커")) + "<small>" + esc(w.get("worker", "")) + "</small>",
                            esc(location.get("branch") or "—"), anchor("/run", run_id, run_id)])
        headers = ["기록 시각", "역할", "스킬", "실행기", "이벤트", "작업 내용", "워커", "브랜치", "실행 ID"]
    body += '<section class="panel">' + table(headers, records, "표시할 에이전트 기록이 없습니다.")
    return page(root, "에이전트 로그", body + pager("/agents", query, number, len(items) > PAGE_SIZE) + "</section>", "/agents")


def mcp_view(root, db, history, query, number):
    body = heading("MCP 연결")
    clients = [[tag("connected" if r["connected"] else "offline"), esc(r["client"]),
                esc(display_path(root, r["path"])), esc(harness_history.timestamp(r["seen"])),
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
        [[esc(key), tag(task["status"]), esc(task["stage"]), esc(task["engine"]), esc(display_path(root, task["path"])),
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


def knowledge_view(root, db, query, number):
    title = "에이전트 회고·안티패턴"
    body = heading(title) + search_form("/knowledge", query)
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} if db else set()
    pattern = query.get("q", "").casefold()
    states = {"proposed": "검토 후보", "accepted": "채택", "dismissed": "제외"}
    rows = []
    if "lessons" in tables:
        counts = {}
        if "lesson_checks" in tables:
            counts = {key: (total, repeats) for key,total,repeats in db.execute(
                "SELECT lesson,COUNT(*),SUM(outcome='recurred') FROM lesson_checks GROUP BY lesson")}
        for key,project,run,state,data in db.execute("SELECT id,project,run,status,data FROM lessons ORDER BY rowid DESC"):
            item = json.loads(data)
            role = activity.AGENTS.get(item.get("role"), "프로젝트 공통")
            if pattern and pattern not in " ".join((key, project, run, data, role, states[state])).casefold():
                continue
            checks, repeats = counts.get(key, (0, 0))
            rows.append([esc(project), esc(role), esc(states[state]), log_text(item["symptom"]), log_text(item["cause"]),
                         log_text(item["evidence"]), log_text(item["prevention"]), f"{checks} / {repeats}",
                         anchor("/run", run, run), esc(key)])
    start = (number-1)*PAGE_SIZE
    body += '<section class="panel"><h2>재발 방지 검사</h2>' + table(
        ["프로젝트","적용 역할","상태","문제","원인","근거","예방 검사","검사 / 재발","최초 실행","교훈 ID"],
        rows[start:start+PAGE_SIZE], "기록된 교훈이 없습니다.") + "</section>"
    notes = []
    if "feedback" in tables:
        for key, project, run, target, source, note, dismissed, linked in db.execute("""
            SELECT f.id,f.project,f.run,f.role,f.source,f.note,f.dismissed,
                   EXISTS(SELECT 1 FROM lesson_occurrences o WHERE o.feedback=f.id)
            FROM feedback f ORDER BY f.rowid DESC"""):
            role = activity.AGENTS.get(target, target)
            label = {"user":"사용자 피드백", "worker":"워커 관찰", "rework":"재작업 지적"}.get(source, source)
            if pattern and pattern not in " ".join((key, project, run, role, target, label, note)).casefold():
                continue
            notes.append([esc(project), esc(role), esc(label), log_text(note),
                          "제외" if dismissed else "후보에 연결됨" if linked else "검토 대기", anchor("/run", run, run), esc(key)])
    body += '<section class="panel"><h2>피드백과 재작업</h2>' + table(
        ["프로젝트","적용 역할","출처","관찰 내용","상태","실행","피드백 ID"],
        notes[start:start+PAGE_SIZE], "기록된 피드백이 없습니다.") + "</section>"
    body += pager("/knowledge", query, number, start+PAGE_SIZE < max(len(rows), len(notes)))
    return page(root, title, body, "/knowledge")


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
         esc(workspace.runtime_dir(root) / "workflows.sqlite3"), "이 워크스페이스의 Run · 워커 이벤트"],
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
    runtime = workspace.runtime_dir(root)
    dbpath = runtime / "workflows.sqlite3"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send(self, data, mime, filename=None, board=False):
            raw = data.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-src about:; img-src data:; font-src data:; frame-ancestors 'none'" if board else "default-src 'none'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'")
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
                if url.path == "/run-picker.js":
                    return self.send(PICKER_SCRIPT.read_text(encoding="utf-8"), "text/javascript")
                if runtime.is_symlink() or dbpath.is_symlink():
                    return self.send_error(403)
                if url.path == "/archive":
                    path = runtime / "journals" / key
                    if (Path(key).name != key or not key.endswith(".md") or path.parent.is_symlink()
                            or path.is_symlink() or not path.is_file()):
                        return self.send_error(404)
                    content = '<a class="crumb" href="/history">← 실행 목록</a><section class="panel"><pre>' + esc(path.read_text(encoding="utf-8")) + '</pre></section>'
                    return self.send(page(root, key, content), "text/html")
                query = {k: v[0] for k, v in parse_qs(url.query).items() if k in {"q", "source", "state", "page", "live", "run", "field", "project", "scope"}}
                number = min(10000000, max(1, int(query.pop("page", "1"))))
                if url.path == "/style-guides":
                    return self.send(design_guides(root), "text/html")
                if url.path == "/catalog":
                    group = parse_qs(url.query).get("group", ["agents"])[0]
                    return self.send(catalog_view(root, group, query.get("q", "")), "text/html")
                if url.path.startswith("/profile/"):
                    return self.send(profile_view(root, url.path[len("/profile/"):], query, number), "text/html")
                with ExitStack() as stack:
                    db = (stack.enter_context(closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)))
                          if dbpath.is_file() else None)
                    if url.path == "/report":
                        if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='reports'").fetchone() or not db.execute(
                                "SELECT 1 FROM reports WHERE id=?", (key,)).fetchone():
                            return self.send_error(404)
                        return self.send(reports.load(runtime / "reports", key)[0], "text/html", board=True)
                    if url.path == "/reports":
                        rows = []
                        if db and db.execute("SELECT 1 FROM sqlite_master WHERE name='reports'").fetchone():
                            entries = db.execute("""SELECT d.id,d.run,d.step,d.status,i.repository,i.number FROM reports d
                                LEFT JOIN run_issues i ON d.run=i.run ORDER BY d.rowid DESC LIMIT 51 OFFSET ?""",
                                ((number-1)*50,))
                            for doc, run_id, step, state, repo, issue in entries:
                                rows.append([esc(f"{repo}#{issue}" if issue else "—"), anchor("/run", run_id, run_id),
                                    esc(activity.STEPS.get(step, step)), esc(state), anchor("/report", doc, "HTML 열기")])
                        body = heading("작업 보고서") + table(["담당 이슈","실행","단계","결과","문서"], rows[:50],
                            "저장된 작업 보고서가 없습니다.") + pager("/reports", {}, number, len(rows)>50)
                        return self.send(page(root, "작업 보고서", body, "/reports"), "text/html")
                    if url.path == "/health":
                        return self.send(health_view(root, db), "text/html")
                    if url.path == "/ui-reviews":
                        return self.send(review_archive(root, db, query.get("q", "")), "text/html")
                    if url.path == "/team-preview":
                        if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='team_design_events'").fetchone():
                            return self.send_error(404)
                        entry = team_design.latest(db, key, parse_qs(url.query).get("revision", [""])[0]) or {}
                        proposal = entry.get("proposal", {})
                        digest = proposal.get("digest", "")
                        if not re.fullmatch("[0-9a-f]{64}", digest):
                            return self.send_error(404)
                        path = ui_review.local_file(runtime / "design-proposals", digest + "/comparison.html")
                        data = path.read_bytes()
                        if ui_review.digest(data) != proposal["html_sha256"]:
                            return self.send_error(409)
                        return self.send(data.decode("utf-8"), "text/html", board=True)
                    if url.path == "/ui-board":
                        version = parse_qs(url.query).get("version", [""])[0]
                        if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='ui_reviews'").fetchone():
                            return self.send_error(404)
                        row = db.execute("SELECT path,revision FROM ui_reviews WHERE run=? AND version=?", (key,version)).fetchone()
                        if not row:
                            return self.send_error(404)
                        path = ui_review.local_file(runtime / "ui-reviews", row[0])
                        data = path.read_bytes()
                        if ui_review.digest(data) != row[1]:
                            return self.send_error(409)
                        return self.send(data.decode("utf-8"), "text/html", board=True)
                    if url.path == "/knowledge":
                        return self.send(knowledge_view(root, db, query, number), "text/html")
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
                                view = index(root, rows, query, number, db)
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
                    docs = []
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='reports'").fetchone():
                        docs = db.execute("SELECT id,step,status FROM reports WHERE run=? ORDER BY rowid", (key,)).fetchall()
                    return self.send(detail(root, key, run, events, docs), "text/html")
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
