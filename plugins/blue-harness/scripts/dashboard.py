"""Local, read-only views of the active workspace's SQLite history and journals."""
from contextlib import closing
from datetime import datetime
import fcntl
import hashlib
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs, urlencode, urlsplit

import activity
import workspace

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
    notes = "".join("<li>" + esc(note) + "</li>" for note in item["notes"])
    children = "".join(tree_html(child) for child in item["children"])
    return (f'<li class="node"><div class="node-title">{esc(item["title"])}</div>'
            + (f'<ul class="notes">{notes}</ul>' if notes else "")
            + (f'<ol class="branch">{children}</ol>' if children else "") + "</li>")


def page(root, title, body):
    return ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<link rel="stylesheet" href="/dashboard.css"><title>' + esc(title) + ' · Blue Harness</title></head><body>'
            '<header><div class="mast"><a class="brand" href="/"><span class="mark" aria-hidden="true"></span>'
            'Blue Harness</a><span class="workspace" title="' + esc(root) + '">' + esc(root.name or root) +
            '</span></div></header><main>' + body + '</main></body></html>')


def metadata(run_id, run, external, last):
    source = "Orca" if run_id.startswith("orca:") else ("로컬 하네스" if run else "CLI 세션")
    state = (run or {}).get("state", "recorded")
    task = ((run or {}).get("policy_return") or run or {}).get("task")
    if external:
        state, task = external["state"], external["task"]
    flow = (run or {}).get("workflow")
    return dict(id=run_id, task=task or run_id, source=source, state=state,
                flow=activity.WORKFLOWS.get(flow, flow) or "", time=local_time(last.partition("]")[0].lstrip("[")))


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
        coordinators = {}
        for run_id, line in db.execute("SELECT run,message FROM events WHERE instr(message,?)>0 ORDER BY seq",
                                       (" | " + activity.COORDINATOR,)):
            payload = line.partition(" | ")[2]
            if payload.startswith(activity.COORDINATOR):
                coordinators[run_id] = json.loads(payload[len(activity.COORDINATOR):])
        # SQLite selects message from the row supplying MAX(seq).
        query = """SELECT e.run,r.data,e.message,max(e.seq) FROM events e
                   LEFT JOIN runs r ON r.id=e.run GROUP BY e.run ORDER BY max(e.seq) DESC"""
        for run_id, data, last, _ in db.execute(query):
            names.add(activity.document_path(runtime, run_id).name)
            run = current_state(runtime, json.loads(data)) if data else None
            rows.append(metadata(run_id, run, coordinators.get(run_id), last))
    journals = runtime / "journals"
    if journals.is_dir() and not journals.is_symlink():
        for path in sorted(journals.glob("*.md")):
            if path.name not in names and path.is_file() and not path.is_symlink():
                rows.append(dict(id=path.name, task=path.stem, source="저장된 문서", state="recorded",
                                 flow="", time=datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                                 archive=True))
    return rows


def index(root, rows):
    entries = []
    for row in rows:
        url = href("/archive" if row.get("archive") else "/run", row["id"])
        entries.append(f'<a class="row" href="{esc(url)}"><div><strong>{esc(row["task"])}</strong>'
                       f'<small>{esc(row["source"])} · {esc(row["flow"] or row["id"])}</small></div>'
                       f'{tag(row["state"])}<time>{esc(row["time"])}</time><span aria-hidden="true">→</span></a>')
    body = (f'<div class="heading"><div><p class="crumb">워크스페이스 / 활동</p><h1>실행 기록</h1></div>'
            '<a class="button" href="/">새로고침</a></div>'
            f'<section class="panel"><h2>작업 목록 <span>{len(rows)}</span></h2>')
    if entries:
        body += '<div class="row legend"><span>작업 / 조정자</span><span>상태</span><span>최근 활동</span></div>' + "".join(entries)
    else:
        body += '<p class="empty">아직 실행 기록이 없습니다. 이 워크스페이스에서 작업을 실행한 후 새로고침하세요.</p>'
    return page(root, "실행 기록", body + "</section>")


def detail(root, run_id, run, events):
    latest = None
    for event in reversed(events):
        value = event.partition(" | ")[2]
        if value.startswith(activity.COORDINATOR):
            latest = json.loads(value[len(activity.COORDINATOR):])
            break
    info = metadata(run_id, run, latest, events[-1] if events else "")
    tree, links = activity.execution_tree(run_id, run, events)
    body = (f'<a href="/" class="crumb">← 실행 목록</a><div class="heading"><div><h1>{esc(info["task"])}</h1>'
            f'<p class="meta">{esc(info["source"])} · {esc(run_id)} · {esc(info["time"])}</p></div>{tag(info["state"])}</div>'
            f'<div class="actions"><a class="button" href="{esc(href("/run", run_id))}">새로고침</a>'
            f'<a class="button primary" href="{esc(href("/journal", run_id))}">Markdown 다운로드</a></div>')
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
    return page(root, info["task"], body)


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
                    content = '<a class="crumb" href="/">← 실행 목록</a><section class="panel"><pre>' + esc(path.read_text(encoding="utf-8")) + '</pre></section>'
                    return self.send(page(root, key, content), "text/html")
                if not dbpath.is_file():
                    if url.path == "/":
                        return self.send(index(root, catalog(None, runtime)), "text/html")
                    return self.send_error(404)
                with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)) as db:
                    if url.path == "/":
                        return self.send(index(root, catalog(db, runtime)), "text/html")
                    if url.path not in {"/run", "/journal"}:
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
