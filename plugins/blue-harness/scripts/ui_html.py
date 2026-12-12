"""실제 HTML과 프로젝트의 로컬 스타일·이미지를 한 페이지에 묶는다."""
import base64
from html import escape
from html.parser import HTMLParser
import mimetypes
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from hashlib import sha256


class SourcePage(HTMLParser):
    def __init__(self, root):
        super().__init__(convert_charrefs=False)
        self.root = root
        self.files = {}
        self.parts = []
        self.in_style = False

    def read(self, path):
        if self.root not in path.parents or not path.is_file() or path.stat().st_size > 20 * 1024 * 1024:
            raise ValueError(f"프로젝트 안에서 확인할 수 있는 HTML 리소스가 필요합니다: {path.name}")
        data = path.read_bytes()
        self.files[path.relative_to(self.root).as_posix()] = sha256(data).hexdigest()
        return data

    def resource(self, ref, base):
        url = urlsplit(ref)
        if url.scheme or url.netloc or not url.path:
            raise ValueError("외부 리소스는 프로젝트에서 해석한 자체 포함 HTML로 내보내세요.")
        name = unquote(url.path)
        return ((self.root / name.lstrip("/")) if name.startswith("/") else (base / name)).resolve()

    def asset(self, ref, base):
        if ref.startswith(("data:", "#")):
            return ref
        path = self.resource(ref, base)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = base64.b64encode(self.read(path)).decode("ascii")
        fragment = urlsplit(ref).fragment
        return f"data:{mime};base64,{data}" + ("#" + fragment if fragment else "")

    def css(self, text, base):
        if re.search(r"@import\b", text, re.I):
            raise ValueError("CSS import는 프로젝트 빌드에서 하나로 묶은 스타일시트를 사용하세요.")
        return re.sub(r"""url\(\s*(['"]?)(.*?)\1\s*\)""",
                      lambda m: 'url("' + self.asset(m[2], base) + '")', text, flags=re.I | re.S)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in {"base", "script", "iframe", "object", "embed"} or "srcset" in values or (
                tag == "meta" and values.get("http-equiv", "").lower() in {"refresh", "content-security-policy"}):
            raise ValueError("동적 문서는 프로젝트 렌더러로 해당 상태의 정적 HTML을 내보내세요.")
        if tag == "link" and "stylesheet" in values.get("rel", "").lower().split():
            path = self.resource(values.get("href", ""), self.base)
            css = self.css(self.read(path).decode("utf-8"), path.parent)
            media = escape(values.get("media", "all"), quote=True)
            self.parts.append(f'<style media="{media}">' + css + '</style>')
            return
        if tag == "style":
            self.in_style = True
        if any(k in values for k in ("src", "poster", "style")):
            result = []
            for key, value in attrs:
                if key in {"src", "poster"} and value:
                    value = self.asset(value, self.base)
                if key == "style" and value:
                    value = self.css(value, self.base)
                result.append(key if value is None else key+'="'+escape(value, quote=True)+'"')
            self.parts.append("<" + tag + " " + " ".join(result) + ">")
        else:
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        self.parts.append("</" + tag + ">")
        if tag == "style":
            self.in_style = False

    def handle_data(self, data):
        self.parts.append(self.css(data, self.base) if self.in_style else data)

    def handle_decl(self, decl):
        self.parts.append("<!" + decl + ">")

    def handle_entityref(self, name):
        self.parts.append("&" + name + ";")

    def handle_charref(self, name):
        self.parts.append("&#" + name + ";")

    def bundle(self, entry):
        self.base = entry.parent
        self.feed(self.read(entry).decode("utf-8"))
        self.close()
        return "".join(self.parts).encode()
