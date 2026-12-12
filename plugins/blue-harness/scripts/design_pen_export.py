"""Pen Desktop의 읽기 전용 MCP 명령으로 캔버스의 화면 프레임을 PNG로 내보낸다."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import platform
from queue import Empty, Queue
import re
import subprocess
import tempfile
from threading import Thread
import time

_RETRY = "macOS Pen Desktop에서 원본 .pen을 열고 다시 시도하세요."
_FRAME_LIST = """
const frames = Get((node, ctx) => {
    if (node.enabled === false || node.reusable || node.placeholder) {
        ctx.skipChildren();
        return;
    }
    if (node.type === "group") return;
    ctx.skipChildren();
    if (node.type === "frame") return {id: node.id, title: node.name || node.id};
});
Print("BLUE_HARNESS_FRAMES", frames);
"""


def _desktop():
    binary_name = "mcp-server-darwin-" + {"arm64": "arm64", "x86_64": "x64"}.get(platform.machine(), "")
    if platform.system() == "Darwin":
        for base in (Path("/Applications"), Path.home() / "Applications"):
            app = base / "Pen.app"
            binary = app / "Contents/Resources/app.asar.unpacked/out" / binary_name
            if binary.is_file() and os.access(binary, os.X_OK):
                return app, binary
    raise ValueError(f"지원되는 Pen Desktop MCP를 찾지 못했습니다. {_RETRY}")


class _DesktopSession:
    def __init__(self, binary):
        self.process = subprocess.Popen([str(binary), "-app", "desktop"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        text=True, encoding="utf-8")
        self.responses = Queue()
        self.serial = 0
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.responses.put(json.loads(line))
        except (OSError, UnicodeError, json.JSONDecodeError):
            # request() reports a disconnected or incompatible desktop bridge.
            pass
        finally:
            self.responses.put(None)

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(timeout=1)
        self.process.stdin.close()
        self.process.stdout.close()

    def request(self, method, params, *, notify=False, timeout=12):
        msg = dict(jsonrpc="2.0", method=method, params=params)
        if not notify:
            self.serial += 1
            msg["id"] = self.serial
        self.process.stdin.write(json.dumps(msg) + "\n")
        self.process.stdin.flush()
        if notify:
            return
        end = time.monotonic() + timeout
        while True:
            try:
                result = self.responses.get(timeout=max(0, end - time.monotonic()))
            except Empty:
                raise ValueError(f"Pen Desktop 응답 시간이 초과되었습니다. {_RETRY}") from None
            if result is None:
                raise ValueError(f"Pen Desktop 연결이 종료되었습니다. {_RETRY}")
            if result.get("id") == self.serial:
                if "error" in result:
                    raise ValueError(f"Pen Desktop이 요청을 처리하지 못했습니다. {_RETRY}")
                return result["result"]

    def tool(self, name, args, *, timeout=12):
        res = self.request("tools/call", dict(name=name, arguments=args), timeout=timeout)
        if res.get("isError"):
            raise ValueError(f"Pen Desktop의 {name} 요청이 실패했습니다. {_RETRY}")
        return "\n".join(t["text"] for t in res["content"] if t["type"] == "text")

    def connect(self, source):
        self.request("initialize", dict(protocolVersion="2024-11-05", capabilities={},
                                        clientInfo=dict(name="blue-harness", version="1")))
        self.request("notifications/initialized", {}, notify=True)
        # The desktop bridge registers its client asynchronously after the MCP handshake.
        time.sleep(1)
        self.require_active(source, wait=6)

    def require_active(self, source, *, wait=0):
        end = time.monotonic() + wait
        while True:
            state = self.tool("get_app_state", dict(include_schema=False, include_canvas_design=False,
                                                    include_scripts_and_shaders=False))
            if f"- Currently active canvas editor: `{source}`" in state.splitlines():
                return
            if time.monotonic() >= end:
                raise ValueError(f"요청한 Pen 문서가 활성 캔버스인지 확인할 수 없습니다. {_RETRY}")
            time.sleep(0.2)


def export_frames(source: Path, output: Path) -> list[dict]:
    """연결된 .pen의 화면 ID, 이름과 실제 렌더링된 1배율 PNG의 절대 경로를 반환한다."""
    source, output = Path(source).resolve(), Path(output).resolve()
    if source.suffix.lower() != ".pen" or not source.is_file():
        raise ValueError(f"원본 .pen 파일을 찾을 수 없습니다: {source}")
    app, binary = _desktop()
    try:
        subprocess.run(["/usr/bin/open", "-g", "-a", str(app), str(source)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        session = _DesktopSession(binary)
        try:
            session.connect(source)

            def execute(code, timeout=12):
                return session.tool("execute", dict(filePath=str(source), input=code), timeout=timeout)

            listing = execute(_FRAME_LIST)
            match = re.search(r"^BLUE_HARNESS_FRAMES (.+)$", listing, re.M)
            if not match:
                raise ValueError(f"Pen에서 화면 프레임 목록을 읽을 수 없습니다. {_RETRY}")
            frames = json.loads(match[1])
            if not frames:
                raise ValueError("이 Pen 캔버스에는 내보낼 최상위 화면 프레임이 없습니다.")
            ids = [f["id"] for f in frames]
            if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key) for key in ids) or len(set(ids)) != len(ids):
                raise ValueError("Pen 프레임 식별자를 고유한 파일명으로 사용할 수 없습니다.")
            output.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=output, prefix=".pen-export-") as temp:
                session.require_active(source)
                execute(f'Export({json.dumps(ids)}, "png", {json.dumps(temp)}, {{scale:1}})', timeout=120)
                session.require_active(source)
                files = []
                for frame in frames:
                    png = Path(temp) / (frame["id"] + ".png")
                    data = png.read_bytes()
                    if not data.startswith(b"\x89PNG\r\n\x1a\n") or not data.endswith(b"IEND\xaeB`\x82"):
                        raise ValueError(f"Pen이 완전한 PNG를 생성하지 못했습니다. {_RETRY}")
                    name = f"{frame['id']}-{hashlib.sha256(data).hexdigest()}.png"
                    files.append((png, output / name))
                for frame, (png, dest) in zip(frames, files):
                    os.replace(png, dest)
                    frame["path"] = str(dest)
            return frames
        finally:
            session.close()
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Pen 화면을 내보내지 못했습니다. {_RETRY}") from exc
