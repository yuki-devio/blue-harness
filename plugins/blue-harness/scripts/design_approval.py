"""Extract approved screen visuals and UX links from the immutable comparison HTML."""
from __future__ import annotations
import base64
import re
import hashlib
from html import escape
from html.parser import HTMLParser
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from ui_review import PLATFORMS


class ApprovedBoard(HTMLParser):
    def __init__(self):
        super().__init__()
        self.states = []
        self.state = None
        self.legacy = False
        self.figure = 0
        self.in_figure = False
        self.text_tag = None
        self.text = []
        self.target = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section":
            if "data-screen-id" not in attrs:
                self.legacy = True
                return
            width, height = map(int, attrs["data-viewport"].split("x"))
            self.state = dict(screen_id=attrs["data-screen-id"], id=attrs["id"], platform=attrs["data-platform"],
                              logical_state=attrs["data-logical-state"], status=attrs["data-design-status"],
                              width=width, height=height, transitions=[])
            self.figure = 0
        if self.state is None:
            return
        if tag == "figure":
            self.figure += 1
            self.in_figure = True
        elif self.in_figure and self.figure == 2 and tag in ("img", "iframe"):
            self.state["visual"] = (tag, attrs["src" if tag == "img" else "srcdoc"])
        elif tag in ("h2", "p", "li") and not self.in_figure:
            self.text_tag, self.text, self.target = tag, [], None
        elif tag == "a" and attrs.get("data-design-tool") == "figma":
            url = attrs.get("href", "")
            if re.fullmatch(r"https://www\.figma\.com/design/[A-Za-z0-9]+/_\?node-id=[0-9]+-[0-9]+", url):
                self.state["figma_url"] = url
        elif tag == "a" and self.text_tag == "li":
            self.target = attrs["href"][1:] if attrs["href"].startswith("#") else attrs["href"]

    def handle_data(self, data):
        if self.state is not None and self.text_tag and self.target is None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if self.state is None:
            return
        if tag == self.text_tag:
            value = "".join(self.text).strip()
            if tag == "h2":
                prefix = PLATFORMS[self.state["platform"]] + " · "
                self.state["title"] = value[len(prefix):] if value.startswith(prefix) else value
            elif tag == "p" and value.startswith("진입 동작 · "):
                self.state["trigger"] = value[len("진입 동작 · "):]
            elif tag == "li" and self.target:
                self.state["transitions"].append(dict(action=(value[:-2] if value.endswith(" →") else value).strip(), to=self.target))
            self.text_tag = None
        elif tag == "figure":
            self.in_figure = False
        elif tag == "section":
            self.states.append(self.state)
            self.state = None


def chrome_binary():
    override = os.environ.get("BLUE_HARNESS_CHROME")
    if override:
        return shutil.which(override)
    for name in ("chromium", "google-chrome", "chromium-browser", "google-chrome-stable", "msedge"):
        binary = shutil.which(name)
        if binary:
            return binary
    locations = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                 Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if os.environ.get(key):
            locations.append(Path(os.environ[key]) / "Google/Chrome/Application/chrome.exe")
    return next((str(p) for p in locations if p.is_file()), None)


def render_html(doc, width, height):
    chrome = chrome_binary()
    if not chrome:
        raise ValueError("HTML 시안을 렌더링할 Chrome/Chromium 경로를 BLUE_HARNESS_CHROME에 지정하세요.")
    with tempfile.TemporaryDirectory(prefix="blue-ui-") as tmp:
        folder = Path(tmp).resolve()
        page = folder / "screen.html"
        output = folder / "screen.png"
        # The Chrome window can have a minimum width larger than a phone. The iframe
        # fixes the product viewport independently of the outer screenshot dimensions.
        policy = "default-src 'none'; frame-src about:; img-src data:; font-src data:; style-src 'unsafe-inline'"
        page.write_text('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
                        f'content="{policy}"><style>*{{margin:0}}iframe{{display:block;border:0;'
                        f'width:{width}px;height:{height}px}}</style><iframe sandbox="allow-same-origin" '
                        f'srcdoc="{escape(doc, quote=True)}"></iframe>', encoding="utf-8")
        args = [chrome, "--headless", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-background-networking", "--run-all-compositor-stages-before-draw", "--hide-scrollbars", "--force-device-scale-factor=1",
                f"--user-data-dir={folder / 'profile'}", f"--window-size={width},{height}",
                "--virtual-time-budget=1000", f"--screenshot={output}", page.as_uri()]
        try:
            subprocess.run(args, check=True, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Chrome에서 승인 HTML 시안을 렌더링할 수 없습니다.") from exc
        data = output.read_bytes() if output.is_file() else b""
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", data[16:24]) != (width, height):
            raise ValueError("브라우저에서 승인된 뷰포트 크기의 PNG를 얻지 못했습니다.")
        return data


def read_board(path: Path, revision: str, assets: Path) -> list[dict]:
    board = path.read_bytes()
    if hashlib.sha256(board).hexdigest() != revision:
        raise ValueError("승인된 비교서의 SHA-256과 현재 파일이 일치하지 않습니다.")
    parser = ApprovedBoard()
    try:
        parser.feed(board.decode("utf-8"))
        parser.close()
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("승인 비교서의 화면 식별자·플랫폼·뷰포트를 확인하세요.") from exc
    if parser.legacy and parser.states:
        raise ValueError("기존 형식과 새 형식의 화면이 한 비교서에 섞여 있습니다.")
    if not parser.states:
        return []
    by_id = {s["id"] for s in parser.states}
    if len(by_id) != len(parser.states):
        raise ValueError("승인 비교서에서 중복 화면 상태 ID를 발견했습니다.")
    if assets.is_symlink():
        raise ValueError("화면 자산 폴더에는 실제 디렉터리가 필요합니다.")
    assets.mkdir(parents=True, exist_ok=True)
    rendered = {}
    for state in parser.states:
        width, height = state["width"], state["height"]
        if (not all(0 < n <= 12000 for n in (width, height)) or not state.get("title")
                or not state.get("trigger") or not state.get("visual")
                or any(edge["to"] not in by_id for edge in state["transitions"])):
            raise ValueError("승인 비교서의 화면과 이동 상태 근거가 불완전합니다.")
        kind, visual = state.pop("visual")
        cache_key = (kind, visual, width, height)
        if cache_key not in rendered:
            if kind == "iframe":
                data = render_html(visual, width, height)
            else:
                prefix = "data:image/png;base64,"
                if not visual.startswith(prefix):
                    raise ValueError("승인 비교서에 내장된 PNG 캡처가 필요합니다.")
                data = base64.b64decode(visual[len(prefix):], validate=True)
                if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("승인 비교서의 캡처가 PNG 형식이 아닙니다.")
            filename = hashlib.sha256(data).hexdigest() + ".png"
            target = assets / filename
            # Content-addressed atomic replacement also repairs an incomplete old copy.
            with tempfile.NamedTemporaryFile(dir=assets, delete=False) as stream:
                stream.write(data)
            Path(stream.name).replace(target)
            rendered[cache_key] = "assets/" + filename
        state["asset"] = rendered[cache_key]
    return parser.states
