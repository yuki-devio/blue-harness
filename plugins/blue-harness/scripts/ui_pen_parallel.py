"""한 이슈의 독립 UX 흐름을 같은 Pen 문서의 전용 프레임에 배정한다."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
import json
from pathlib import Path
import re
from uuid import uuid4

import ui_figma
import ui_review
import workers
import workspace


def load_plan(directory, raw_flows, *, provider="pen"):
    spec = workspace.read_object(ui_review.local_file(directory, "screens.json"))
    states = spec.get("states")
    if not isinstance(states, list) or not all(isinstance(s, dict) for s in states):
        raise ValueError("Pen 분배에는 화면 상태 목록이 필요합니다.")
    ids = [state.get("id") for state in states]
    if not all(isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key) for key in ids) or len({key.casefold() for key in ids}) != len(ids):
        raise ValueError("캔버스 상태 ID는 고유한 영문·숫자 식별자여야 합니다.")
    if not isinstance(raw_flows, list) or len(raw_flows) < (1 if provider == "figma" else 2):
        raise ValueError("캔버스에 배정할 UX 흐름이 부족합니다.")
    claimed = set()
    flow_ids = set()
    flows = []
    integration = spec.get(provider + "_integration")
    if integration is not None and not isinstance(integration, dict):
        raise ValueError("통합 프레임에 task와 states가 필요합니다.")
    assignments = [*raw_flows, dict(integration, id="integration")] if integration is not None else raw_flows
    for item in assignments:
        if not isinstance(item, dict):
            raise ValueError("Pen 흐름에는 id, task, states가 필요합니다.")
        key, task, frames = (item.get(k) for k in ("id", "task", "states"))
        if (not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", key)
                or key.casefold() in flow_ids or not isinstance(task, str) or not task.strip()
                or not isinstance(frames, list) or not frames or not all(isinstance(s, str) and s in ids for s in frames)
                or len(set(frames)) != len(frames) or claimed.intersection(frames)):
            raise ValueError("흐름마다 고유한 이름과 담당 프레임, 작업 설명이 필요합니다.")
        flow_ids.add(key.casefold())
        claimed.update(frames)
        flows.append(dict(id=key, task=task, states=frames))
    if claimed != set(ids):
        raise ValueError("모든 캔버스 프레임에 담당 흐름을 하나씩 지정하세요.")
    return spec, flows[:len(raw_flows)]


def design(directory, context, raw_flows, invoke, runtime, runtimes, observer, log, project_rules):
    import ui_pen_canvas
    from workflow import read_result

    figma = context.get("figma_target")
    provider = "figma" if figma else "pen"
    spec, flows = load_plan(directory, raw_flows, provider=provider)
    hashes = {}
    for state in spec["states"]:
        if state.get("kind") == "existing":
            ui_review.verified_baseline(directory, Path(context["source_directory"]), state, hashes)
    if figma:
        canvas = ui_figma.check(spec, figma)
        ui_figma.show(canvas)
    else:
        canvas = ui_pen_canvas.prepare(directory, spec)
    by_id = {state["id"]: state for state in spec["states"]}
    pool_size = min(len(flows), len(runtimes)) if runtimes else min(len(flows), 3)
    worker_settings = runtimes or [runtime] * pool_size
    states = set()
    log(observer["worker"], provider + " 시안 설계", str(canvas))

    def dispatch(flow, cli, worker, integration=False):
        job = directory / "workers" / flow["id"]
        job.mkdir(parents=True)
        brief = dict(canvas=str(canvas), source_directory=context["source_directory"],
                     draft_directory=str(directory), flow=flow, project_rules=project_rules,
                     style_guide=context["style_guide"], frames=[by_id[key] for key in flow["states"]])
        for k in ("work_issue", "ui_change", "ui_source", "previous_preview", "ui_flow"):
            if k in context:
                brief[k] = context[k]
        prompt = ("UI/UX 설계 워커다. 프로젝트와 적용 폴더의 지침을 따르며 실제 소스와 기준 캡처를 확인한다. "
                  "Pen MCP로 canvas의 절대 경로를 명시해 담당 프레임만 편집한다. 화면을 직접 그려 비어 있는 프레임이나 "
                  "기준 화면만 남기지 않는다. 기존 배경과 변경 범위·전이·스타일 가이드를 따른다. "
                  "필요한 이미지 자산은 판 안의 pen-assets/<flow.id>/에만 두고 문서 상대 경로를 쓴다. "
                  "다른 프레임을 편집하거나 디스크에서 .pen을 직접 덮어쓰지 않는다. "
                  "완료 결과는 JSON {status,summary}다. 연결 또는 작업 실패는 blocked와 reason, "
                  "정책 선택은 decision과 question을 반환한다. HTML은 코디네이터가 생성한다.\n")
        if figma:
            origin, nodes = ui_figma.nodes(spec)
            brief["frame_urls"] = {k: ui_figma.node_url(origin, nodes[k]) for k in flow["states"]}
            prompt = ui_figma.WORKER
        if integration:
            prompt += "완료된 다른 프레임의 요소를 재사용해 결합된 화면과 교차 동작을 확인한다.\n"
        response = invoke(cli, job, prompt + json.dumps(brief, ensure_ascii=False),
                          writable=True, capture=True, observer=dict(observer, worker=worker))
        if response.returncode:
            raise ValueError(f"{cli} 종료 코드 {response.returncode}")
        result = read_result(response.stdout.decode())
        if result["status"] not in {"ok", "decision", "blocked"}:
            raise ValueError("설계 워커가 ok, decision 또는 blocked 결과를 반환해야 합니다.")
        return result

    def wave(assignments, *, integration=False):
        pending = {}
        failures = []
        with ThreadPoolExecutor(max_workers=pool_size) as executor:
            for index, flow in enumerate(assignments):
                cli = runtime if integration else worker_settings[index % len(worker_settings)]
                worker = dict(observer["worker"], worker=uuid4().hex[:12], parent=observer["worker"]["worker"], runtime=cli)
                log(worker, "오케스트레이터 배정", f"{flow['id']} · {flow['task']}")
                future = executor.submit(copy_context().run, dispatch, flow, cli, worker, integration)
                pending[future] = flow, worker
            for future in as_completed(pending):
                flow, worker = pending[future]
                try:
                    result = future.result()
                except (ValueError, OSError) as exc:
                    result = dict(status="blocked", summary=str(exc), reason=str(exc))
                log(worker, "완료" if result["status"] == "ok" else "대기 · " + result["status"], result["summary"])
                if result["status"] != "ok":
                    failures.append(result)
                else:
                    states.update(flow["states"])
        return next((r for r in failures if r["status"] == "decision"), failures[0] if failures else None)

    failure = wave(flows)
    if not failure and spec.get(provider + "_integration"):
        failure = wave([dict(spec[provider + "_integration"], id="integration")], integration=True)
    if failure:
        return failure
    if states != set(by_id):
        raise ValueError("완료되지 않은 프레임이 있습니다.")
    if figma:
        assignments = list(flows)
        if spec.get("figma_integration"):
            assignments.append(dict(spec["figma_integration"], id="integration"))
        ui_figma.finish(directory, spec, assignments)
        return dict(status="ok", summary="Figma 시안 설계 완료", figma_canvas=canvas)
    ui_pen_canvas.finish(directory, canvas, spec)
    (directory / "screens.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    return dict(status="ok", summary="독립 UX 흐름 합류", pen_canvas=str(canvas))
