"""Orca의 병렬 시안 Dispatch가 공유할 캔버스를 준비하고 결과를 한 판으로 가져온다."""
import json
from pathlib import Path
import shutil
import tempfile

import design_master
import ui_pen_canvas
import ui_pen_parallel
import ui_review
import workspace


def _plan_digest(manifest):
    # The exported PNG replaces 'after'. All task boundaries, source evidence,
    # transitions and annotations must still refer to the design the lead assigned.
    states = [{k: v for k, v in state.items() if k != "after"} for state in manifest["states"]]
    data = dict(manifest, states=states)
    return ui_review.digest(json.dumps(data, ensure_ascii=False, sort_keys=True).encode())


def prepare(directory, plan_file):
    raw = json.loads(plan_file.read_text(encoding="utf-8"))
    raw_flows = raw.get("pen_flows") if isinstance(raw, dict) else raw
    manifest, flows = ui_pen_parallel.load_plan(directory, raw_flows)
    plan = dict(flows=flows, integration=manifest.get("pen_integration"), manifest=_plan_digest(manifest),
                canvas=str(directory / "draft.pen"))
    receipt = directory / "orca-pen-plan.json"
    if receipt.exists() and workspace.read_object(receipt) != plan:
        raise ValueError("배정 후 시안 계획이 변경됐습니다. 수정판 폴더에서 새로 배정하세요.")
    ui_pen_canvas.prepare(directory, manifest)
    design_master.write(receipt, json.dumps(plan, ensure_ascii=False, indent=2).encode())
    return plan


def finish(directory):
    plan = workspace.read_object(ui_review.local_file(directory, "orca-pen-plan.json"))
    manifest, _ = ui_pen_parallel.load_plan(directory, plan["flows"])
    if _plan_digest(manifest) != plan["manifest"]:
        raise ValueError("배정 후 화면 상태·기준 자료가 변경됐습니다. 새 판으로 검토하세요.")
    canvas = ui_review.local_file(directory, "draft.pen")
    ui_pen_canvas.finish(directory, canvas, manifest)
    design_master.write(directory / "screens.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode())
    versions = {str(path.relative_to(directory)): ui_review.digest(path.read_bytes()) for path in _assets(directory, manifest)}
    design_master.write(directory / "pen-output.json", json.dumps(versions, sort_keys=True).encode())
    return dict(canvas=str(canvas), manifest=str(directory / "screens.json"), states=len(manifest["states"]))


def _assets(directory, manifest):
    names = {"draft.pen", "screens.json", "pen-baselines.json"}
    for state in manifest["states"]:
        names.add(state["after"])
        if state.get("before"):
            names.add(state["before"])
            names.add(str(Path(state["before"]).with_suffix(".capture.json")))
    resources = directory / "pen-assets"
    if resources.is_symlink():
        raise ValueError("Pen 자료 폴더에 심볼릭 링크를 사용할 수 없습니다.")
    for path in resources.rglob("*"):
        if path.is_symlink():
            raise ValueError("Pen 자료 폴더에 심볼릭 링크를 사용할 수 없습니다.")
        if path.is_file():
            names.add(path.relative_to(directory).as_posix())
    # Images attached by Pen may be relative to the draft outside pen-assets.
    # Carry the precisely referenced resources and reject remote visual dependencies
    # so the archived canvas can still open when disconnected.
    pending = [workspace.read_object(ui_review.local_file(directory, "draft.pen"))]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            pending.extend(node.values())
            refs = [node.get("scriptUri"), node.get("shaderUri")]
            if node.get("type") in ("image", "video"):
                refs.append(node.get("url"))
            for ref in refs:
                if isinstance(ref, str) and ref and not ref.startswith("data:"):
                    names.add(ui_review.local_file(directory, ref).relative_to(directory).as_posix())
    return [ui_review.local_file(directory, name) for name in sorted(names)]


def archive(directory, target):
    """Freeze the editable Pen and its relative files alongside the reviewed HTML."""
    if not (directory / "orca-pen-plan.json").exists():
        return None
    versions = workspace.read_object(ui_review.local_file(directory, "pen-output.json"))
    manifest = workspace.read_object(directory / "screens.json")
    sources = _assets(directory, manifest)
    if set(versions) != {p.relative_to(directory).as_posix() for p in sources}:
        raise ValueError("내보낸 뒤 Pen 자료 구성이 바뀌었습니다. 시안을 다시 내보내세요.")
    bundle = target / "pen"
    if bundle.resolve() != bundle:
        raise ValueError("로컬 보관 폴더 경로를 확인하세요.")
    # Concurrent importers publish only a complete bundle, preserving the first
    # editable source for an already registered visual revision.
    if bundle.exists():
        for source in sources:
            if ui_review.digest(source.read_bytes()) != versions[source.relative_to(directory).as_posix()]:
                raise ValueError("내보낸 뒤 Pen 원본 또는 이미지가 변경되었습니다. 시안을 다시 내보내세요.")
        return str(ui_review.local_file(bundle, "draft.pen"))
    with tempfile.TemporaryDirectory(dir=target, prefix=".pen-bundle-") as tmp:
        staged = Path(tmp) / "pen"
        staged.mkdir()
        for source in sources:
            name = source.relative_to(directory)
            copy = staged / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copy)
            if ui_review.digest(copy.read_bytes()) != versions[name.as_posix()]:
                raise ValueError("내보낸 뒤 Pen 원본 또는 이미지가 변경되었습니다. 시안을 다시 내보내세요.")
        staged.rename(bundle)
    return str(ui_review.local_file(bundle, "draft.pen"))
