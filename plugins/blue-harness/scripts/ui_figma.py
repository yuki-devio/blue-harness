"""One configured Figma Design file per service, with issue sections and local revision exports."""
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
import webbrowser

import workspace


def file_url(value):
    if not isinstance(value, str):
        raise ValueError("ui_review.figma_file에 Figma Design 파일 링크를 지정하세요.")
    parsed = urlsplit(value)
    match = re.fullmatch(r"/design/([A-Za-z0-9]+)(?:/[^/]*)?/?", parsed.path)
    if parsed.scheme != "https" or parsed.netloc not in {"www.figma.com", "figma.com"} or not match:
        raise ValueError("https://www.figma.com/design/… 형식의 서비스 시안 파일 링크가 필요합니다.")
    return "https://www.figma.com/design/" + match[1]


def assignment(config, issue, run):
    import issues
    return dict(file=file_url(config["figma_file"]), page="이슈 시안",
                section=issues.issue_key(issue) if issue else "run:" + run, run=run)


def nodes(spec):
    info = spec.get("figma")
    if not isinstance(info, dict):
        raise ValueError("screens.json에 Figma 파일, 섹션과 프레임 배정을 기록하세요.")
    origin = file_url(info.get("file"))
    frames = info.get("frames")
    if not isinstance(frames, dict) or set(frames) != {s["id"] for s in spec["states"]}:
        raise ValueError("모든 UX 상태에 Figma 프레임을 하나씩 배정하세요.")
    ids = [info.get("section_id"), *frames.values()]
    if not all(isinstance(i, str) and re.fullmatch(r"[0-9]+:[0-9]+", i) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Figma 섹션·프레임의 실제 고유 노드 ID가 필요합니다.")
    return origin, frames


def node_url(origin, node):
    return origin + "/_?node-id=" + node.replace(":", "-")


def check(spec, target):
    origin, _ = nodes(spec)
    if origin != target["file"] or any(spec["figma"].get(k) != target[k] for k in ("section", "run")):
        raise ValueError("Figma 서비스 파일, 이슈 섹션 또는 실행 ID가 배정과 다릅니다.")
    return node_url(origin, spec["figma"]["section_id"])


def show(url):
    print("Figma 작업 시안 · " + url, file=sys.stderr, flush=True)
    try:
        webbrowser.open(url)
    except (OSError, webbrowser.Error):
        pass  # Remote/headless hosts still receive the direct link.


WORKER = """UI/UX 설계 워커다. 원격 Figma MCP의 use_figma로 frame_urls에 배정된 노드만 편집한다.
기존 실제 화면과 프로젝트 디자인 가이드를 기준으로 맡은 흐름의 상태를 설계한다. 다른 워커의 프레임과 공용 원본은 수정하지 않는다.
download_assets로 완성된 각 노드를 원래 뷰포트와 pixel_ratio의 PNG로 내보내 현재 작업 폴더의 <상태ID>.png로 저장한다.
서명 URL을 받을 수 없는 환경은 get_screenshot(enableBase64Response=true)의 실제 PNG를 같은 크기로 검증 후 사용한다.
각 파일의 실제 대상 노드를 대조해 현재 폴더의 exports.json에 {"상태ID":"실제 노드ID"} 객체를 기록한다.
스크린샷을 임의 생성하지 않는다. 실패하면 blocked 및 사유를 보고한다. JSON {status,summary}로 결과를 반환한다.
"""


def finish(directory, spec, assignments):
    import ui_review
    from design_master import write
    _, frames = nodes(spec)
    states = {s["id"]: s for s in spec["states"]}
    hashes = {}
    for flow in assignments:
        folder = Path("workers") / flow["id"]
        receipt = workspace.read_object(ui_review.local_file(directory, (folder / "exports.json").as_posix()))
        if receipt != {k: frames[k] for k in flow["states"]}:
            raise ValueError("내보낸 Figma 프레임이 해당 워커의 배정과 다릅니다.")
        for key in flow["states"]:
            state = states[key]
            path = (folder / (key + ".png")).as_posix()
            data, size = ui_review.capture(directory, path, state.get("viewport"))
            ratio = state.get("pixel_ratio", 1)
            viewport = state.get("viewport")
            if (not isinstance(viewport, list) or len(viewport) != 2 or type(ratio) not in (int, float)
                    or not 0 < ratio <= 10 or not all(type(x) is int and x > 0 for x in viewport)
                    or any(abs(n - dim * ratio) >= 1 for n, dim in zip(size, viewport))):
                raise ValueError(f"{key}의 Figma PNG 크기가 배정된 뷰포트와 다릅니다.")
            state["after"] = path
            hashes[key] = ui_review.digest(data)
    spec["figma"]["exports"] = hashes
    write(directory / "screens.json", json.dumps(spec, ensure_ascii=False, indent=2).encode())


def plan_signature(spec):
    import ui_review
    figma = {key: value for key, value in spec["figma"].items() if key != "exports"}
    states = [{key: value for key, value in state.items() if key != "after"} for state in spec["states"]]
    return ui_review.digest(json.dumps(dict(spec, figma=figma, states=states), sort_keys=True).encode())


def prepare_orca(directory, target, flows):
    from design_master import write
    import ui_pen_parallel
    spec, assignments = ui_pen_parallel.load_plan(directory, flows, provider="figma")
    url = check(spec, target)
    origin, frames = nodes(spec)
    plan = dict(target=target, manifest=plan_signature(spec), flows=assignments, integration=spec.get("figma_integration"), canvas=url,
                frames={k: node_url(origin, node) for k, node in frames.items()})
    receipt = directory / "orca-figma-plan.json"
    if receipt.exists():
        if workspace.read_object(receipt) != plan:
            raise ValueError("배정 후 변경된 시안은 새 판에서 준비하세요.")
    else:
        write(receipt, json.dumps(plan, ensure_ascii=False).encode())
    show(url)
    return plan


def finish_orca(directory):
    import ui_pen_parallel
    import ui_review
    plan = workspace.read_object(ui_review.local_file(directory, "orca-figma-plan.json"))
    spec, flows = ui_pen_parallel.load_plan(directory, plan["flows"], provider="figma")
    origin, frames = nodes(spec)
    if (check(spec, plan["target"]) != plan["canvas"] or plan_signature(spec) != plan["manifest"]
            or {k: node_url(origin, n) for k, n in frames.items()} != plan["frames"]):
        raise ValueError("처음 배정한 Figma 프레임 또는 통합 범위가 달라졌습니다.")
    if plan["integration"]:
        flows.append(dict(plan["integration"], id="integration"))
    finish(directory, spec, flows)
    from design_master import write
    write(directory / "orca-figma-finished.json", json.dumps({"manifest": ui_review.digest(
        (directory / "screens.json").read_bytes())}).encode())
    return dict(canvas=plan["canvas"], states=len(frames))
