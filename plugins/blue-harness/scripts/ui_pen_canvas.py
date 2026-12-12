"""이슈의 실제 기준 화면으로 병렬 Pen 작업 문서를 준비하고 편집된 프레임을 회수한다."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile

import design_pen_export
import ui_review


def available():
    try:
        design_pen_export._desktop()
        return True
    except ValueError:
        return False


def _frames(directory, manifest):
    frames = []
    bindings = {}
    states = manifest.get("states")
    if not isinstance(states, list) or not states:
        raise ValueError("Pen 캔버스에 배치할 화면 상태가 필요합니다.")
    x = 0
    for state in states:
        key = state.get("id") if isinstance(state, dict) else None
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key) or key in bindings:
            raise ValueError("Pen 프레임에는 고유한 화면 상태 ID가 필요합니다.")
        size = state.get("viewport")
        if not isinstance(size, list) or len(size) != 2 or not all(type(v) is int and 0 < v <= 12000 for v in size):
            raise ValueError(f"{key}의 실제 화면 너비와 높이가 필요합니다.")
        ratio = state.get("pixel_ratio", 1)
        if type(ratio) not in (int, float) or not 0 < ratio <= 10:
            raise ValueError(f"{key}의 화면 배율을 확인하세요.")
        frame = dict(type="frame", id=key, name=ui_review.required(state, "title"), x=x, y=0,
                     layout="none", clip=True, width=size[0], height=size[1], children=[])
        baseline = None
        pixels = None
        if state.get("kind") == "existing":
            before = ui_review.required(state, "before")
            data, actual = ui_review.capture(directory, before, size)
            if Path(before).suffix.lower() != ".png" or any(abs(n - dim * ratio) >= 1 for n, dim in zip(actual, size)):
                raise ValueError(f"{key}의 기존 화면에는 실제 기기 크기·배율의 원본 PNG가 필요합니다.")
            baseline = hashlib.sha256(data).hexdigest()
            pixels = list(actual)
            frame["fill"] = {"type": "image", "url": "./" + before, "mode": "fit"}
        elif state.get("kind") != "new" or state.get("before"):
            raise ValueError(f"{key}의 기존 또는 신규 화면 구분을 확인하세요.")
        bindings[key] = dict(viewport=size, pixel_ratio=ratio, baseline=baseline, pixels=pixels)
        frames.append(frame)
        x += size[0] + 96
    return frames, bindings


def _check_directory(directory):
    directory = Path(directory).absolute()
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("이슈 시안 판의 실제 폴더가 필요합니다.")
    return directory


def prepare(directory, manifest):
    directory = _check_directory(directory)
    canvas = directory / "draft.pen"
    metadata = directory / "pen-baselines.json"
    frames, bindings = _frames(directory, manifest)
    if canvas.exists() or metadata.exists():
        ui_review.local_file(directory, canvas.name)
        if json.loads(ui_review.local_file(directory, metadata.name).read_bytes()) != bindings:
            raise ValueError("다른 화면·소스로 준비한 Pen 시안입니다. 새 판에서 시작하세요.")
    else:
        with canvas.open("x", encoding="utf-8") as out:
            json.dump({"version": "2.17", "children": frames}, out, ensure_ascii=False)
        with metadata.open("x", encoding="utf-8") as out:
            json.dump(bindings, out)
    print(f"UI/UX 설계 캔버스 · {canvas.as_uri()}", file=sys.stderr, flush=True)
    with design_pen_export.opened_document(canvas, foreground=True):
        return canvas


def _check_resources(directory, value):
    if isinstance(value, list):
        for item in value:
            _check_resources(directory, item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in ("scriptUri", "shaderUri") or (key == "url" and value.get("type") == "image"):
                if not isinstance(item, str) or not item:
                    raise ValueError("Pen 자산의 파일 경로가 필요합니다.")
                if not item.startswith("data:image/"):
                    ui_review.local_file(directory, item)
            if key == "children" and not isinstance(item, list):
                raise ValueError("Pen 화면의 일부 레이어가 생략되었습니다.")
            _check_resources(directory, item)


def finish(directory, canvas, manifest):
    directory = _check_directory(directory)
    if canvas != ui_review.local_file(directory, "draft.pen"):
        raise ValueError("현재 시안 판에 연결된 draft.pen을 지정하세요.")
    _, bindings = _frames(directory, manifest)
    if bindings != json.loads(ui_review.local_file(directory, "pen-baselines.json").read_bytes()):
        raise ValueError("Pen 배정 후 기준 화면이나 뷰포트가 변경됐습니다.")
    output = directory / "pen-exports"
    if output.is_symlink():
        raise ValueError("현재 시안 판 안에 PNG를 내보내세요.")
    document = {}
    scales = {key: spec["pixel_ratio"] for key, spec in bindings.items()}
    frames = design_pen_export.export_frames(canvas, output, scales=scales, snapshot=document)
    assets = {}
    for frame in frames:
        key = frame["id"]
        name = Path(frame["path"]).relative_to(directory).as_posix()
        _, actual = ui_review.capture(directory, name, bindings[key]["viewport"])
        expected = bindings[key]["pixels"] or [v * scales[key] for v in bindings[key]["viewport"]]
        if any(abs(n - v) >= 1 for n, v in zip(actual, expected)):
            raise ValueError(f"{key}의 Pen 출력 크기 {actual}가 배정된 크기 {expected}와 다릅니다.")
        assets[key] = name
    nodes = document.get("children", [])
    if set(assets) != set(bindings) or {node["id"] for node in nodes} != set(bindings):
        raise ValueError("Pen에서 회수한 상태 목록이 배정된 화면과 다릅니다.")
    _check_resources(directory, document)
    # Persist the actual edited nodes; reopening the initial scaffold would lose the designs.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as tmp:
        json.dump(document, tmp, ensure_ascii=False)
    Path(tmp.name).replace(canvas)
    for state in manifest["states"]:
        state["after"] = assets[state["id"]]
