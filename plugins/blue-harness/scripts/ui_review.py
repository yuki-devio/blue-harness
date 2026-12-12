"""실제 화면 캡처와 상태 전이를 검증하고 오프라인 화면 비교서를 만든다."""
import argparse
import base64
import hashlib
from html import escape
import json
from pathlib import Path
import re
import os
import shutil
import zlib
import stat
import struct
import tempfile

import ui_figma
from ui_html import SourcePage


def digest(data):
    return hashlib.sha256(data).hexdigest()


def required(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"화면 비교서에 {key} 문자열이 필요합니다.")
    return value.strip()


def local_file(root, name):
    path = root / name
    if Path(name).is_absolute() or ".." in Path(name).parts or path.resolve() != path or not path.is_file():
        raise ValueError(f"화면 비교 자료의 상대 경로를 확인하세요: {name}")
    return path


def capture(directory, name, viewport, *, bundle=False):
    path = local_file(directory, name)
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("화면 캡처 한 장의 크기는 최대 20 MiB입니다.")
    data = path.read_bytes()
    if path.suffix.lower() == ".html":
        if not isinstance(viewport, list) or len(viewport) != 2 or not all(type(n) is int and 1 <= n <= 12000 for n in viewport):
            raise ValueError("소스 렌더링에는 실제 뷰포트 [너비,높이]가 필요합니다.")
        if not data.strip():
            raise ValueError("소스 HTML이 비어 있습니다.")
        data.decode("utf-8")
        return SourcePage(directory).bundle(path) if bundle else data, tuple(viewport)
    if len(data) < 45 or not (data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and data.endswith(b"IEND\xaeB`\x82")):
        raise ValueError(f"실행 화면에서 캡처한 PNG가 필요합니다: {name}")
    width, height = struct.unpack(">II", data[16:24])
    offset = 8
    has_pixels = False
    while offset < len(data):
        if offset + 12 > len(data):
            raise ValueError("PNG 데이터가 잘렸습니다.")
        length = int.from_bytes(data[offset:offset+4], "big")
        end = offset + 8 + length
        if end + 4 > len(data) or zlib.crc32(data[offset+4:end]) != int.from_bytes(data[end:end+4], "big"):
            raise ValueError("PNG 캡처가 손상되었습니다.")
        has_pixels |= data[offset+4:offset+8] == b"IDAT" and length > 0
        offset = end + 4
    if not width or not height or not has_pixels:
        raise ValueError("빈 화면 캡처입니다.")
    return data, (width, height)


def figure(image, title, boxes, size):
    overlays = []
    if not isinstance(boxes, list):
        raise ValueError("표시 영역 배열이 필요합니다.")
    for box in boxes:
        if not isinstance(box, list) or len(box) != 4 or not all(type(n) in (int, float) for n in box):
            raise ValueError("표시 영역에는 백분율 x, y, 너비, 높이가 필요합니다.")
        x, y, w, h = box
        if not (0 <= x < 100 and 0 <= y < 100 and 0 < w <= 100-x and 0 < h <= 100-y):
            raise ValueError("빨간 테두리가 화면 범위를 벗어납니다.")
        overlays.append(f'<i style="left:{x}%;top:{y}%;width:{w}%;height:{h}%"></i>')
    if image.startswith(b"\x89PNG"):
        encoded = base64.b64encode(image).decode("ascii")
        visual = f'<img alt="{title}" src="data:image/png;base64,{encoded}">'
        mode = "실행 화면 캡처"
    else:
        width, height = size
        policy = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'"
        doc = image.decode("utf-8")
        doctype = re.match(r"\s*<!doctype[^>]*>", doc, re.I)
        at = doctype.end() if doctype else 0
        doc = doc[:at] + '<meta http-equiv="Content-Security-Policy" content="' + policy + '">' + doc[at:]
        visual = (f'<svg viewBox="0 0 {width} {height}"><foreignObject width="{width}" height="{height}">'
                  f'<iframe sandbox="" tabindex="-1" title="{title}" width="{width}" height="{height}" '
                  f'srcdoc="{escape(doc, quote=True)}"></iframe></foreignObject></svg>')
        mode = "소스 HTML 렌더링"
    return f'<figure><figcaption>{title} · {mode}</figcaption><div class="shot">' + visual + "".join(overlays) + "</div></figure>"


PLATFORMS = {"desktop-web": "PC 웹", "mobile-web": "모바일 웹", "app": "앱"}


def platform_coverage(spec, states, files, identified=False, *, affected=False):
    scope = spec["platform_scope"]
    if not isinstance(scope, dict) or not scope or scope.keys() - PLATFORMS.keys():
        raise ValueError("platform_scope에 검토할 플랫폼과 프로젝트 근거를 기록하세요.")
    if not affected and set(scope) != set(PLATFORMS):
        raise ValueError("PC 웹·모바일 웹·앱 각각의 적용 여부와 프로젝트 근거가 필요합니다.")
    expected = set()
    for platform, decision in scope.items():
        if (not isinstance(decision, dict) or type(decision.get("applies")) is not bool
                or required(decision, "source") not in files):
            raise ValueError("플랫폼 판단의 원본 경로를 source_files에 포함하세요.")
        required(decision, "reason")
        if decision["applies"]:
            expected.add(platform)
    if identified and not affected:
        expected = set(PLATFORMS)
        if spec.get("platform_exceptions"):
            raise ValueError("각 UX 상태를 세 플랫폼에서 모두 검토하세요. 미구현 플랫폼은 제안 전용입니다.")
    groups = {}
    by_id = {state["id"]: state for state in states}
    routes = {}
    for state in states:
        platform = required(state, "platform")
        logical = required(state, "logical_state")
        key = logical
        if identified:
            screen = required(state, "screen_id")
            if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", state[field])
                       for field in ("screen_id", "logical_state")):
                raise ValueError("screen_id와 logical_state에는 안정적인 영문·숫자 식별자를 사용하세요.")
            if platform not in expected:
                raise ValueError("해당 플랫폼은 이번 시안의 검토 범위에 없습니다.")
            if not scope[platform]["applies"] and (state.get("kind") != "new" or state.get("before")):
                raise ValueError("미구현 플랫폼에는 원본 화면 없이 제안 시안만 표시하세요.")
            key = f"{screen}/{logical}" if affected else (screen, logical)
            events = {}
            if not isinstance(state.get("transitions"), list):
                raise ValueError("상태별 transitions 배열이 필요합니다.")
            for edge in state["transitions"]:
                event = required(edge, "event")
                target = by_id.get(required(edge, "to"))
                if event != edge["event"] or event in events or not target or target.get("platform") != platform:
                    raise ValueError("각 UX 동작은 같은 플랫폼 안에서 고유한 event와 실제 목적 상태가 필요합니다.")
                events[event] = (required(target, "screen_id"), required(target, "logical_state"))
            if not affected and routes.setdefault(key, events) != events:
                raise ValueError(f"{screen}/{logical}에서 각 플랫폼의 대응 동작과 이동 목적 상태를 모두 표시하세요.")
        group = groups.setdefault(key, {})
        viewport = state.get("viewport")
        if platform not in expected or platform in group:
            raise ValueError("적용 대상 플랫폼마다 같은 논리 상태의 시안이 하나씩 필요합니다.")
        if not isinstance(viewport, list) or len(viewport) != 2 or not all(type(n) is int and 0 < n <= 12000 for n in viewport):
            raise ValueError("각 플랫폼의 실제 뷰포트 크기를 기록하세요.")
        group[platform] = viewport[0]
    represented = {platform for widths in groups.values() for platform in widths}
    if expected != represented:
        raise ValueError("적용한다고 선언한 플랫폼마다 실제 화면 시안이 필요합니다.")
    exceptions = spec.get("platform_exceptions", {})
    if not isinstance(exceptions, dict) or exceptions.keys() - groups.keys():
        raise ValueError("플랫폼 예외의 논리 상태를 확인하세요.")
    for key, widths in groups.items():
        excluded = exceptions.get(key, {})
        if not isinstance(excluded, dict) or expected - widths.keys() != excluded.keys():
            raise ValueError(f"{key}의 플랫폼별 시안 또는 해당 상태가 없는 근거가 필요합니다.")
        for platform in excluded:
            required(excluded, platform)
        if "desktop-web" in widths and "mobile-web" in widths and widths["desktop-web"] <= widths["mobile-web"]:
            raise ValueError(f"{key}의 PC·모바일 화면을 실제로 다른 뷰포트에서 렌더링하세요.")
    return {"targets": scope, "exceptions": exceptions}


def verified_baseline(directory, source, state, hashes):
    before, original_size = capture(directory, required(state, "before"), state.get("viewport"))
    receipt_name = str(Path(state["before"]).with_suffix(".capture.json"))
    receipt = json.loads(local_file(directory, receipt_name).read_text(encoding="utf-8"))
    if not isinstance(receipt, dict) or receipt.get("source") != str(source) or receipt.get("sha256") != digest(before):
        raise ValueError("기존 화면의 소스 위치 또는 캡처 근거가 일치하지 않습니다.")
    files_at_capture = receipt.get("files")
    if not isinstance(files_at_capture, dict) or not files_at_capture:
        raise ValueError("기존 화면 캡처의 근거 파일이 빠졌습니다.")
    for name, sha in files_at_capture.items():
        if name not in hashes:
            hashes[name] = digest(local_file(source, name).read_bytes())
        if hashes[name] != sha:
            raise ValueError("기존 화면 캡처 이후 소스가 바뀌었습니다.")
    return before, original_size


def render(directory, source, issue="", *, require_platforms=False, require_all_surfaces=False,
           legacy_revisions=(), surface_mode=None):
    spec = json.loads(local_file(directory, "screens.json").read_text(encoding="utf-8"))
    evidence = required(spec, "capture_evidence")
    files = spec.get("source_files")
    if not isinstance(files, list) or not files or not all(isinstance(name, str) for name in files):
        raise ValueError("기존 화면 또는 디자인 가이드의 실제 source_files가 필요합니다.")
    hashes = {name: digest(local_file(source, name).read_bytes()) for name in files}
    states = spec.get("states")
    if not isinstance(states, list) or not states:
        raise ValueError("검토할 화면 상태가 없습니다.")
    ids = [required(s, "id") for s in states]
    if len(set(ids)) != len(ids) or not all(re.fullmatch(r"[A-Za-z0-9_-]+", key) for key in ids):
        raise ValueError("화면 상태마다 고유한 영문·숫자 ID가 필요합니다.")
    figma = spec.get("figma")
    if figma is not None:
        origin, frames = ui_figma.nodes(spec)
        exports = figma.get("exports")
        if not isinstance(exports, dict) or set(exports) != set(ids):
            raise ValueError("승인 비교서에 모든 Figma 프레임의 실제 PNG 내보내기가 필요합니다.")
    if surface_mode not in (None, "affected", "all"):
        raise ValueError("화면 검토 모드는 affected 또는 all입니다.")
    identified = any("screen_id" in state for state in states)
    affected = surface_mode == "affected"
    if surface_mode is not None and not identified:
        raise ValueError("각 시안에 수정판에서도 유지할 screen_id가 필요합니다.")
    if require_all_surfaces and not identified and not legacy_revisions:
        raise ValueError("새 시안의 각 상태에 screen_id를 지정하고 PC 웹·모바일 웹·앱을 모두 포함하세요.")
    if identified and "platform_scope" not in spec:
        raise ValueError("새 시안에는 platform_scope가 필요합니다.")
    coverage = platform_coverage(spec, states, files, identified, affected=affected) if "platform_scope" in spec else None
    if require_platforms and coverage is None and not legacy_revisions:
        raise ValueError("새 시안에는 플랫폼별 적용 근거(platform_scope)가 필요합니다.")
    state_index = {}
    pixel_states = []
    sections = []
    for state in states:
        key = state["id"]
        title = escape(required(state, "title"))
        if coverage:
            title = escape(PLATFORMS[state["platform"]]) + " · " + title
        description = escape(required(state, "description"))
        trigger = escape(required(state, "trigger"))
        kind = required(state, "kind")
        proposed, size = capture(directory, required(state, "after"), state.get("viewport"), bundle=True)
        if coverage and proposed.startswith(b"\x89PNG"):
            ratio = state.get("pixel_ratio", 1)
            if type(ratio) not in (int, float) or not 0 < ratio <= 10 or abs(state["viewport"][0] * ratio - size[0]) > 1:
                raise ValueError(f"{key}의 PNG 너비와 기록한 뷰포트·배율이 일치하지 않습니다.")
        frame_link = ""
        if figma is not None:
            if not proposed.startswith(b"\x89PNG") or digest(proposed) != exports[key]:
                raise ValueError(f"{key}의 Figma 내보내기와 비교 이미지가 다릅니다.")
            url = ui_figma.node_url(origin, frames[key])
            frame_link = f'<p><a data-design-tool="figma" href="{url}">Figma에서 이 프레임 열기</a></p>'
        boxes = state.get("regions")
        if not isinstance(boxes, list) or not boxes:
            raise ValueError("각 시안의 수정 범위를 regions에 표시하세요.")
        before = b""
        if kind == "existing":
            before, original_size = verified_baseline(directory, source, state, hashes)
            if original_size != size:
                raise ValueError("같은 기기·뷰포트와 배율로 기존 화면과 시안을 캡처하세요.")
            left = figure(before, "현재 화면", [] if identified else state.get("before_regions", []), original_size)
        elif kind == "new" and not state.get("before"):
            left = '<figure><figcaption>신규 화면</figcaption><p>기존 화면 없음</p></figure>'
        else:
            raise ValueError("화면 종류는 existing 또는 new입니다. 신규 화면에는 기존 캡처를 넣지 마세요.")
        proposal = identified and not coverage["targets"][state["platform"]]["applies"]
        if proposal:
            left = '<figure><figcaption>제안 전용</figcaption><p>현재 제품에 구현된 플랫폼 화면이 없습니다.</p></figure>'
        links = []
        transitions = state.get("transitions")
        if not isinstance(transitions, list):
            raise ValueError("상태별 transitions 배열이 필요합니다. 종료 상태는 빈 배열입니다.")
        for edge in transitions:
            target = required(edge, "to")
            if target not in ids:
                raise ValueError(f"연결할 화면 상태가 없습니다: {target}")
            label = escape(required(states[ids.index(target)], "title"))
            event_attr = f' data-event="{escape(edge["event"], quote=True)}"' if identified else ""
            links.append(f'<li{event_attr}>{escape(required(edge,"action"))} → <a href="#{target}">{label}</a></li>')
        attributes = ""
        if coverage:
            width, height = state["viewport"]
            attributes = (f' data-platform="{state["platform"]}" data-logical-state="{escape(state["logical_state"], quote=True)}"'
                          f' data-viewport="{width}x{height}" data-pixel-ratio="{escape(str(state.get("pixel_ratio", 1)), quote=True)}"')
        if identified:
            status = "proposal" if proposal else "live"
            attributes += f' data-screen-id="{state["screen_id"]}" data-design-status="{status}"'
        sections.append(f'<section id="{key}"{attributes}><h2>{title}</h2><p>{description}</p><p>진입 동작 · {trigger}</p>'
                        + frame_link + '<div class="pair">' + left + figure(proposed, "변경 시안", boxes, size) + '</div>'
                        + ('<ul>' + ''.join(links) + '</ul>' if links else '<p>이 흐름의 종료 상태</p>') + '</section>')
        if proposed.startswith(b"\x89PNG") and (kind == "new" or before.startswith(b"\x89PNG")):
            pixel_states.append(key)
        state_index[key] = dict(signature=digest(sections[-1].encode()),
                                targets=[edge["to"] for edge in transitions])
        if coverage:
            state_index[key]["logical_state"] = state["logical_state"]
        if identified:
            state_index[key]["screen_id"] = state["screen_id"]
    nav = ' · '.join(f'<a href="#{s["id"]}">{escape(s["title"])}</a>' for s in states)
    if coverage:
        nav = " · ".join(f'<a href="#{s["id"]}">{PLATFORMS[s["platform"]]} · {escape(s["title"])}</a>' for s in states)
        coverage_lines = []
        for platform, label in PLATFORMS.items():
            if platform not in coverage["targets"]:
                continue
            decision = coverage["targets"][platform]
            status = "적용" if decision["applies"] else "범위 밖"
            if identified and not affected and not decision["applies"]:
                status = "제안 전용"
            coverage_lines.append(f"{label} · {status} · {decision['reason']} ({decision['source']})")
        for key, excluded in coverage["exceptions"].items():
            coverage_lines.extend(f"{key} · {PLATFORMS[platform]} 제외 · {reason}" for platform, reason in excluded.items())
        evidence += " / " + " / ".join(coverage_lines)
    style = ('*{box-sizing:border-box}body{font:16px/1.5 system-ui;margin:2vw;color:#182135}section{padding:20px 0;border-top:1px solid #aaa}'
             '.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}figure{margin:0;background:#f3f5f8;padding:8px}'
             'figcaption{font-weight:700}.shot{position:relative}.shot img,.shot svg{width:100%;display:block}.shot iframe{border:0;pointer-events:none}.shot i{position:absolute;border:3px solid #e11;pointer-events:none}')
    if affected:
        style += ('section:target{outline:2px solid #365ab2;outline-offset:4px;scroll-margin:1rem}'
                  'section ul{display:flex;flex-wrap:wrap;gap:8px;padding:0;list-style:none}'
                  'section li{position:relative;border:1px solid #aab7ca;border-radius:6px;padding:8px 12px}'
                  'section li:focus-within,section li:hover{background:#e9effa}'
                  'section li a::after{content:"";position:absolute;inset:0}')
    board = ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
             '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; frame-src about:; img-src data:; font-src data:; style-src \'unsafe-inline\'">'
              '<title>화면 변경 검토</title><style>' + style + '</style><main><h1>화면 변경 검토</h1>'
             + ('<p>담당 이슈 · ' + escape(issue) + '</p>' if issue else '') + '<nav>' + nav +
             '</nav><details><summary>실행·캡처 근거</summary><p>' + escape(evidence) + '</p><pre>' +
             escape("\n".join(f"{name} · {sha}" for name, sha in hashes.items())) + '</pre></details>' + ''.join(sections) + '</main></html>').encode()
    if require_platforms and coverage is None and digest(board) not in legacy_revisions:
        raise ValueError("이전 등록 판과 다른 새 시안에는 platform_scope가 필요합니다.")
    if require_all_surfaces and not identified and digest(board) not in legacy_revisions:
        raise ValueError("새 판에는 안정적인 screen_id와 세 플랫폼의 전체 UX 상태가 필요합니다.")
    path = directory / "comparison.html"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        stream.write(board)
    Path(stream.name).replace(path)
    review = dict(path=str(path), revision=digest(board), source_files=hashes, states=ids,
                  state_index=state_index, source_root=str(source), captured_states=pixel_states)
    if coverage:
        review["platform_coverage"] = coverage
    # Standalone renderers and the workflow must refer to the same final board.
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as receipt:
        json.dump(review, receipt, ensure_ascii=False)
    Path(receipt.name).replace(directory / "comparison-result.json")
    return review


def verify_board(review):
    path = Path(review["path"])
    if path.resolve() != path or digest(path.read_bytes()) != review["revision"]:
        raise ValueError("비교서가 변경되었습니다. 수정 요청으로 새 시안을 생성하세요.")


def verify(review, source):
    verify_board(review)
    for name, expected in review["source_files"].items():
        if digest(local_file(source, name).read_bytes()) != expected:
            raise ValueError("검토 중 화면 원본이 바뀌었습니다. 수정 요청으로 다시 캡처하세요.")


def review_scope(preview, guide, previous):
    """Only independent checks from the immediately preceding revision can be inherited."""
    states = preview["states"]
    full = dict(mode="full", required=states)
    if not previous or not preview.get("state_index"):
        return full
    current = preview["state_index"]
    old = previous.get("state_index", {})
    checks = previous.get("checks", {})
    if (not old or set(old) != set(checks) or set(current) != set(states)
            or previous.get("source_root") != preview.get("source_root")
            or previous.get("source_files") != preview.get("source_files")
            or previous.get("platform_coverage") != preview.get("platform_coverage")
            or previous.get("guide_revision") != guide["revision"]):
        return full
    changed = {key for key in old.keys() | current.keys() if old.get(key) != current.get(key)}
    changed.update(item["state"] for item in previous["findings"])
    if not changed:
        # A user can request an interaction change that isn't visible in still captures.
        return full
    # Shared component changes can alter wrapping on a sibling platform.
    changed_groups = {(graph[k].get("screen_id"), graph[k]["logical_state"]) for graph in (old, current) for k in changed
                      if k in graph and graph[k].get("logical_state")}
    for graph in (old, current):
        changed.update(k for k, node in graph.items() if (node.get("screen_id"), node.get("logical_state")) in changed_groups)
    affected = set(changed)
    for graph in (old, current):
        for origin, node in graph.items():
            targets = node["targets"]
            if origin in changed:
                affected.update(targets)
            if changed.intersection(targets):
                affected.add(origin)
    required_states = [key for key in states if key in affected]
    if not required_states or len(required_states) == len(states):
        return full
    return dict(mode="incremental", previous_revision=previous["revision"], required=required_states)


def prior_validation(db, run_id, version):
    import reports
    row = db.execute("""SELECT v.report, u.revision, u.status FROM ui_reviews u LEFT JOIN ui_validations v
        ON v.run=u.run AND v.version=u.version WHERE u.run=? AND u.rowid < COALESCE(
        (SELECT rowid FROM ui_reviews WHERE run=? AND version=?), 9223372036854775807)
        ORDER BY u.rowid DESC LIMIT 1""", (run_id, run_id, version)).fetchone()
    if not row or not row[0] or row[2] == "취소":
        return None
    data = json.loads(row[0])
    if "document" in data:
        data = reports.load(reports.directory(db), data["document"])[1]["validation"]
    return data if data.get("revision") == row[1] else None


def validation(result, preview, guide, root, previous=None):
    from urllib.parse import urlsplit
    data = result.get("validation")
    if not isinstance(data, dict) or data.get("revision") != preview["revision"] or data.get("guide_revision") != guide["revision"]:
        raise ValueError("현재 시안과 스타일 가이드 판에 대응하는 독립 검증 결과가 필요합니다.")
    checks = data.get("checks")
    scope = review_scope(preview, guide, previous)
    states = set(preview["states"])
    if not isinstance(checks, dict) or not set(scope["required"]) <= checks.keys() <= states:
        raise ValueError("필수 화면 상태에 대한 독립 검증 근거가 필요합니다.")
    for state in checks:
        required(checks, state)
    refs = data.get("comparisons")
    if not isinstance(refs, list) or (not refs and preview.get("review_level") != "interaction"):
        raise ValueError("실제 서비스의 화면·동작을 대조한 출처와 관찰 결과가 필요합니다.")
    for ref in refs:
        required(ref, "service")
        required(ref, "observation")
        source = required(ref, "source")
        url = urlsplit(source)
        if not (url.scheme in ("http", "https") and url.hostname):
            local_file(root, source)
    findings = data.get("findings")
    if not isinstance(findings, list) or bool(findings) != (result["status"] == "rework"):
        raise ValueError("수정 지적이 있는 판은 재작업 후 검증하세요.")
    for finding in findings:
        if required(finding, "state") not in checks:
            raise ValueError("지적 대상 화면 상태를 확인하세요.")
        required(finding, "problem")
        required(finding, "fix")
    inherited = [key for key in preview["states"] if key not in checks]
    layout = {}
    if preview.get("platform_coverage"):
        observations = data.get("layout")
        if not isinstance(observations, dict) or observations.keys() != checks.keys():
            raise ValueError("직접 검사한 각 상태에 행동 위계·배치·조작 관찰(layout)을 기록하세요.")
        flagged = {finding["state"] for finding in findings}
        for key, observation in observations.items():
            for field in ("hierarchy", "geometry", "interaction"):
                required(observation, field)
            verdict = required(observation, "verdict")
            if verdict not in {"ok", "rework"} or verdict == "rework" and key not in flagged:
                raise ValueError(f"{key} 배치 결함은 독립 검증의 재작업 지적으로 연결하세요.")
        layout = {key: previous["layout"][key] for key in inherited}
        layout.update(observations)
    merged = {key: previous["checks"][key] for key in inherited}
    merged.update(checks)
    return dict(data, checks=merged, layout=layout, platform_coverage=preview.get("platform_coverage"), scope=dict(scope, inherited=inherited),
                state_index=preview.get("state_index", {}), source_root=preview.get("source_root"),
                source_files=preview["source_files"])


def design_candidates(root):
    import workspace
    configured = workspace.ownership(root).get("projects", {})
    candidates = set()
    for project in configured.values():
        for label, document in project.get("documents", {}).items():
            if re.search(r"시안|화면|와이어|wireframe|mockup|디자인|prototype|screen", label, re.I):
                candidates.update(document.get("examples", []))
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in workspace.SKIP and
                   not (Path(folder) / d).is_symlink()]
        for name in files:
            path = Path(folder) / name
            if path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            if path.suffix.lower() in {".pen", ".fig", ".sketch"} or (
                path.suffix.lower() in {".html", ".htm", ".md", ".pdf", ".svg", ".png"} and
                re.search(r"시안|화면설계|화면정의|wireframes?|mockups?|prototypes?|screen[-_]design", relative, re.I)
            ):
                candidates.add(relative)
    return sorted(candidates)


def design_targets(root, directory):
    spec = json.loads(local_file(directory, "screens.json").read_text(encoding="utf-8"))
    paths = spec.get("design_targets")
    if not isinstance(paths, list):
        raise ValueError("확인한 기존 팀 시안을 design_targets 배열에 기록하세요. 없으면 []입니다.")
    targets = {}
    for name in paths:
        if not isinstance(name, str) or any(p.startswith(".") for p in Path(name).parts):
            raise ValueError("기존 팀 시안의 워크스페이스 상대 경로가 필요합니다.")
        path = local_file(root, name)
        if path.suffix.lower() not in {".pen", ".fig", ".sketch", ".html", ".htm", ".md", ".mdx", ".svg", ".png",
                                       ".jpg", ".webp", ".pdf", ".xd", ".drawio", ".pptx"} and name not in design_candidates(root):
            raise ValueError("팀 시안 파일의 형식을 확인하세요.")
        targets[name] = digest(path.read_bytes())
    return targets


def stage_targets(root, review, staging):
    for name, expected in review["design_targets"].items():
        source = local_file(root, name)
        if digest(source.read_bytes()) != expected:
            raise ValueError(f"팀 시안이 검토 중 변경되었습니다. 새 판으로 재검토하세요: {name}")
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def apply_targets(root, review, staging, hashes):
    for name, expected in review["design_targets"].items():
        target = local_file(root, name)
        data = local_file(staging, name).read_bytes()
        if digest(data) != hashes[name]:
            raise ValueError("검토용 작업 사본이 변경되었습니다.")
        current = digest(target.read_bytes())
        if current == hashes[name]:
            continue
        if current != expected:
            raise ValueError(f"팀 시안이 변경되었습니다. 덮어쓰기 전에 다시 확인하세요: {name}")
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            temp = Path(out.name)
            out.write(data)
        try:
            os.chmod(temp, stat.S_IMODE(target.stat().st_mode))
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)


def archived(db, query=""):
    import reports
    if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='ui_reviews'").fetchone():
        return []
    sql = """SELECT u.run,u.version,u.revision,u.path,u.status,i.repository,i.number
             FROM ui_reviews u LEFT JOIN run_issues i ON i.run=u.run"""
    args = []
    if query:
        match = re.fullmatch(r"(?:(?:https://github[.]com/)?([\w.-]+/[\w.-]+)(?:/issues/|#)|#?)([1-9][0-9]*)/?", query.strip())
        if not match:
            return []
        repo, number = match.groups()
        sql += " WHERE i.number=?"
        args.append(number)
        if repo:
            sql += " AND i.repository=? COLLATE NOCASE"
            args.append(repo)
    keys = ("run", "version", "revision", "path", "status", "repository", "number")
    has_reports = db.execute("SELECT 1 FROM sqlite_master WHERE name='ui_validations'").fetchone()
    if has_reports:
        sql = sql.replace(" FROM ui_reviews", ",v.report FROM ui_reviews").replace(" LEFT JOIN run_issues", " LEFT JOIN ui_validations v ON v.run=u.run AND v.version=u.version LEFT JOIN run_issues")
    items = []
    for row in db.execute(sql + " ORDER BY u.rowid DESC", args):
        item = dict(zip(keys, row))
        if has_reports and row[-1]:
            validation = json.loads(row[-1])
            item["validation"] = (reports.load(reports.directory(db), validation["document"])[1]["validation"]
                                  if "document" in validation else validation)
        items.append(item)
    return items


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--surface-mode", choices=("affected", "all"), default="affected")
    args = parser.parse_args()
    print(json.dumps(render(args.directory.resolve(), args.source.resolve(), surface_mode=args.surface_mode), ensure_ascii=False))
