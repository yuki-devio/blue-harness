"""Store and verify the exact before/after files behind a team-design review."""
import base64
import difflib
from html import escape
import json
import os
from pathlib import Path
import stat
import tempfile
from urllib.parse import quote

import design_pen_export
import ui_review
import workspace


def _identity(proposal):
    fields = {k: proposal[k] for k in ("run_id", "revision", "targets", "manual_only", "html_sha256")}
    return ui_review.digest(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode())


def _directory(root):
    base = workspace.state_dir(root) / "runtime/design-proposals"
    if base.resolve() != base:
        raise ValueError("팀 시안 제안 폴더 경로를 확인하세요.")
    return base


def _image(data, mime, label):
    encoded = base64.b64encode(data).decode("ascii")
    return f'<figure><figcaption>{escape(label)}</figcaption><img alt="{escape(label)}" src="data:{mime};base64,{encoded}"></figure>'


def _pair(before, after):
    return '<div class="pair">' + before + after + '</div>'


def _frames(path, folder):
    frames = {}
    for frame in design_pen_export.export_frames(path, folder):
        image = Path(frame["path"])
        data, _ = ui_review.capture(folder, image.name, None)
        frames[frame["id"]] = (frame["title"], data)
    if not frames:
        raise ValueError("Pen에서 표시할 프레임을 찾지 못했습니다.")
    return frames


def _pen(before_path, after_path, tmp):
    before = _frames(before_path, tmp / "old-frames")
    after = _frames(after_path, tmp / "new-frames")
    sections = []
    for frame_id in dict.fromkeys([*before, *after]):
        left, right = before.get(frame_id), after.get(frame_id)
        if left == right:
            continue
        title = (right or left)[0]
        sections.append('<h3>' + escape(title) + '</h3>' + _pair(
            _image(left[1], "image/png", "현재 · " + left[0]) if left else '<p>추가한 프레임</p>',
            _image(right[1], "image/png", "반영안 · " + right[0]) if right else '<p>삭제한 프레임</p>'))
    if not sections:
        raise ValueError("Pen 파일은 변경됐지만 내보낸 화면 프레임에서 차이를 식별할 수 없습니다.")
    return "".join(sections)


def _comparison(name, baseline, draft, before, after, tmp):
    if before == after:
        return "<p>변경 없음</p>", False
    suffix = Path(name).suffix.lower()
    if suffix == ".pen":
        try:
            return _pen(baseline, draft, tmp), False
        except (ValueError, OSError) as exc:
            return "<p>Pen에서 두 사본을 열어 검토하세요. " + escape(str(exc)) + "</p>", True
    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        mime = {".jpg": "jpeg", ".jpeg": "jpeg"}.get(suffix, suffix[1:])
        for path, data in ((baseline, before), (draft, after)):
            if suffix == ".png":
                try:
                    ui_review.capture(path.parent, path.name, None)
                except ValueError:
                    return "<p>PNG를 디코딩할 수 없습니다. 두 사본의 형식을 확인하세요.</p>", True
            elif mime == "jpeg":
                if not data.startswith(b"\xff\xd8\xff") or not data.rstrip().endswith(b"\xff\xd9"):
                    return "<p>JPEG 사본의 형식을 확인하세요.</p>", True
            elif mime == "webp":
                if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or int.from_bytes(data[4:8], "little")+8 != len(data):
                    return "<p>WebP 사본의 형식을 확인하세요.</p>", True
            elif data[:6] not in (b"GIF87a", b"GIF89a") or not data.endswith(b";"):
                return "<p>GIF 사본의 형식을 확인하세요.</p>", True
        return _pair(_image(before, "image/"+mime, "현재"), _image(after, "image/"+mime, "반영안")), False
    if suffix in {".md", ".mdx", ".html", ".htm", ".svg", ".drawio", ".txt", ".css", ".json"}:
        try:
            old = before.decode("utf-8").splitlines(keepends=True)
            new = after.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            pass
        else:
            lines = []
            for line in difflib.unified_diff(old, new, fromfile="현재", tofile="반영안"):
                kind = "add" if line.startswith("+") else "del" if line.startswith("-") else "ctx"
                lines.append(f'<span class="{kind}">{escape(line.rstrip(chr(10)))}</span>')
                if not line.endswith("\n"):
                    lines.append('<span>파일 끝 줄바꿈 없음</span>')
            return '<pre>' + "\n".join(lines) + '</pre>', False
    return "<p>원래 디자인 도구에서 두 사본을 직접 비교해야 합니다.</p>", True


def _document(run_id, revision, sections):
    return ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; base-uri \'none\'">'
            '<title>팀 시안 변경 검토</title><style>*{box-sizing:border-box}body{margin:auto;max-width:90rem;padding:24px;'
            'color:#182538;background:#f5f7fa;font:15px/1.5 system-ui}h1{font-size:24px}h2{font-size:18px}'
            'section{padding:16px;margin:16px 0;background:white;border:1px solid #cad3df;border-radius:8px}'
            '.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}figure{margin:0}img{max-width:100%;height:auto}'
            'pre{overflow:auto;tab-size:4}.add{background:#dcf6e5}.del{background:#ffe5e6}small,code,p,h2{overflow-wrap:anywhere}'
            '@media(max-width:620px){.pair{grid-template-columns:1fr}body{padding:10px}}</style>'
            '<main><h1>팀 시안 변경 검토</h1><p>실행 ' + escape(run_id) + ' · 승인된 화면 판 <code>' + escape(revision)
            + '</code></p>' + "".join(sections) + '</main></html>').encode()


def build(root, run_id, review, staging, hashes):
    """Freeze the worker output without writing any team source file."""
    ui_review.verify_board(review)
    originals = review["design_targets"]
    if not originals or set(originals) != set(hashes):
        raise ValueError("승인된 팀 시안과 워커가 제출한 파일 목록이 다릅니다.")
    workspace.prepare_local_state(root)
    base = _directory(root)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    proposal = dict(run_id=run_id, revision=review["revision"], targets={}, manual_only=False)
    with tempfile.TemporaryDirectory(dir=base) as scratch:
        tmp = Path(scratch)
        package = tmp / "proposal"
        sections = []
        for name, expected in sorted(originals.items()):
            if Path(name).as_posix() != name or any(p.startswith(".") for p in Path(name).parts):
                raise ValueError("팀 시안 대상의 상대 경로를 확인하세요.")
            baseline = ui_review.local_file(root, name)
            draft = ui_review.local_file(staging, name)
            before, after = baseline.read_bytes(), draft.read_bytes()
            if ui_review.digest(before) != expected or ui_review.digest(after) != hashes[name]:
                raise ValueError("팀 시안 원본 또는 워커 사본의 내용이 바뀌었습니다. 변경안을 다시 준비하세요.")
            for side, content in (("before", before), ("after", after)):
                target = package / side / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            with tempfile.TemporaryDirectory(dir=tmp) as renders:
                body, manual = _comparison(name, baseline, draft, before, after, Path(renders))
            if ui_review.digest(baseline.read_bytes()) != expected or ui_review.digest(draft.read_bytes()) != hashes[name]:
                raise ValueError("미리보기를 만드는 동안 시안이 변경되었습니다.")
            proposal["targets"][name] = dict(before=expected, after=hashes[name])
            proposal["manual_only"] |= manual
            copies = ""
            if manual:
                copies = ('<p>외부 도구 검토용 사본 · ' + ' · '.join(
                    f'<a href="{side}/{quote(name)}" download>{label}</a> <code>{side}/{escape(name)}</code>'
                    for side, label in (("before", "현재 파일"), ("after", "반영할 파일"))) + '</p>'
                    '<p>이 형식은 로컬 사본을 직접 확인한 뒤 팀 도구에서 수동 반영하세요.</p>')
            note = review.get("scope_notes", {}).get(name)
            scope = '<p><strong>반영 범위</strong> · ' + escape(note) + '</p>' if note else ''
            sections.append('<section><h2>' + escape(name) + '</h2>' + scope + body + copies + '<details><summary>파일 SHA-256</summary>'
                            '<p>현재 ' + expected + '</p><p>반영안 ' + hashes[name] + '</p></details></section>')
        html = _document(run_id, review["revision"], sections)
        proposal["html_sha256"] = ui_review.digest(html)
        proposal["digest"] = _identity(proposal)
        destination = base / proposal["digest"]
        proposal["path"] = str(destination / "comparison.html")
        (package / "comparison.html").write_bytes(html)
        if not destination.exists():
            try:
                package.rename(destination)
            except OSError:
                if not destination.is_dir():
                    raise
        verify(root, review, proposal)
    return proposal


def verify(root, review, proposal):
    """Check the immutable proposal, approved board and all current team file hashes."""
    ui_review.verify_board(review)
    folder = _directory(root) / _identity(proposal)
    if (folder.name != proposal.get("digest") or proposal.get("path") != str(folder / "comparison.html")
            or proposal["revision"] != review["revision"] or folder != folder.resolve()
            or ui_review.digest(ui_review.local_file(folder, "comparison.html").read_bytes()) != proposal["html_sha256"]):
        raise ValueError("승인할 팀 시안 변경 제안의 식별자 또는 검토 HTML이 달라졌습니다.")
    if {name: pair["before"] for name, pair in proposal["targets"].items()} != review["design_targets"]:
        raise ValueError("승인된 팀 시안 원본 목록과 변경 제안이 일치하지 않습니다.")
    for name, pair in proposal["targets"].items():
        for side in ("before", "after"):
            if ui_review.digest(ui_review.local_file(folder, side + "/" + name).read_bytes()) != pair[side]:
                raise ValueError(f"검토한 팀 시안 사본이 변경되었습니다: {name}")
        if ui_review.digest(ui_review.local_file(root, name).read_bytes()) not in (pair["before"], pair["after"]):
            raise ValueError(f"팀 시안 원본이 달라졌습니다. 새 변경안을 검토하세요: {name}")


def apply(root, review, proposal):
    """The caller holds per-target locks and has checked the human decision for this digest."""
    verify(root, review, proposal)
    if proposal["manual_only"]:
        raise ValueError("외부 도구에서 수동 검토·반영해야 하는 팀 시안이 포함되어 있습니다.")
    folder = Path(proposal["path"]).parent
    prepared = []
    try:
        for name, pair in proposal["targets"].items():
            target = ui_review.local_file(root, name)
            if ui_review.digest(target.read_bytes()) == pair["after"]:
                continue
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
                prepared.append((name, Path(temp.name)))
                data = ui_review.local_file(folder, "after/" + name).read_bytes()
                if ui_review.digest(data) != pair["after"]:
                    raise ValueError(f"검토한 팀 시안 사본이 변경되었습니다: {name}")
                temp.write(data)
                os.fchmod(temp.fileno(), stat.S_IMODE(target.stat().st_mode))
        # Prepare all replacements before publishing. On interruption the same digest
        # accepts already-applied files and resumes the remaining ones.
        for name, path in prepared:
            target = ui_review.local_file(root, name)
            pair = proposal["targets"][name]
            if ui_review.digest(target.read_bytes()) != pair["before"]:
                raise ValueError(f"반영 중 팀 시안 원본이 달라졌습니다: {name}")
            path.replace(target)
    finally:
        for _, path in prepared:
            path.unlink(missing_ok=True)
