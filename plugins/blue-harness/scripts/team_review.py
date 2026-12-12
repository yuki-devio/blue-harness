"""Present a local human review of one immutable team design proposal."""
import getpass
import hashlib
import html
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import secrets
from urllib.parse import parse_qs, quote, unquote
import webbrowser


def decision(proposal, *, pull_request=False):
    token = secrets.token_urlsafe(24)
    path = Path(proposal["path"])
    diff = path.read_bytes()
    if hashlib.sha256(diff).hexdigest() != proposal["html_sha256"]:
        raise ValueError("검토할 팀 시안 변경 HTML이 저장된 판과 다릅니다.")
    manual = proposal["manual_only"]
    downloads = {f"{side}/{name}": digest[side] for name, digest in proposal["targets"].items()
                 for side in ("before", "after")} if manual or pull_request else {}
    outcome = {}
    diff_opened = False

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, body, *, download=False):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/octet-stream" if download else "text/html; charset=utf-8")
            if download:
                self.send_header("Content-Disposition", "attachment")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            nonlocal diff_opened
            if self.path == "/"+token+"/diff":
                self.respond(200, diff)
                diff_opened = True
                return
            if self.path.startswith("/"+token+"/"):
                name = unquote(self.path[len(token)+2:])
                copy = path.parent / name
                if name not in downloads or copy.resolve() != copy or path.parent not in copy.parents or not copy.is_file():
                    return self.respond(404, "")
                data = copy.read_bytes()
                if hashlib.sha256(data).hexdigest() != downloads[name]:
                    return self.respond(409, "검토용 사본이 변경되었습니다.")
                return self.respond(200, data, download=True)
            if self.path != "/"+token:
                return self.respond(404, "")
            action = ('<p>외부 디자인 도구에서 확인할 검토용 사본</p><ul>' +
                      "".join(f'<li><a download href="/{token}/{quote(name)}">{html.escape(name)}</a></li>'
                              for name in downloads) + '</ul>' +
                      ('<button name="choice" value="handoff">이 변경을 팀 PR 검토로 인계</button> ' if pull_request else '')
                      if manual or pull_request else
                      '<button name="choice" value="apply">이 변경을 로컬 팀 원본에 반영</button> ')
            self.respond(200, '<!doctype html><html lang="ko"><meta charset="utf-8"><title>팀 시안 변경 검토</title>'
                '<h1>팀 원본에 반영할 변경 검토</h1><iframe sandbox="allow-downloads" src="/'+token+'/diff" title="실제 변경 전후" '
                'style="width:98%;height:70vh"></iframe><form method="post"><p>검토한 판 <code>'+
                html.escape(proposal["digest"])+'</code></p><input type="hidden" name="token" value="'+token+
                '"><label>검토 의견 <input required name="note" maxlength="500"></label> ' + action +
                '<button name="choice" value="defer">보류</button></form>')

        def do_POST(self):
            if self.path != "/"+token or self.headers.get("Origin") != origin:
                return self.respond(403, "요청 출처를 확인하세요.")
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= 8192:
                    raise ValueError
                values = parse_qs(self.rfile.read(size).decode(), max_num_fields=8)
            except ValueError:
                return self.respond(400, "검토 의견을 확인하세요.")
            choices = values.get("choice", [])
            note = values.get("note", [""])[0].strip()
            if (values.get("token") != [token] or choices not in (["apply"], ["defer"], ["handoff"])
                    or (choices == ["apply"] and (manual or pull_request)) or (choices == ["handoff"] and not pull_request) or not 0 < len(note) <= 500):
                return self.respond(400, "판과 검토 의견이 필요합니다.")
            if choices[0] != "defer" and not diff_opened:
                return self.respond(409, "변경 전후 비교를 먼저 여세요.")
            outcome.update(choice=choices[0], note=note, reviewer=getpass.getuser())
            self.respond(200, "결정을 전달했습니다. 반영 결과는 터미널에서 확인하세요.")

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = "http://127.0.0.1:"+str(server.server_port)
        url = origin+"/"+token
        print("팀 시안 검토 · "+url, flush=True)
        webbrowser.open(url)
        while not outcome:
            server.handle_request()
    return outcome
