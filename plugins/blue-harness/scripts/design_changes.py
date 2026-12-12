"""Read team design version pins and compare them with the latest synced source."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import workspace


def _screens(root):
    path = workspace.state_dir(Path(root).resolve()) / "runtime/design-master/index.json"
    if path.resolve() != path:
        raise ValueError("팀 시안 인덱스의 경로를 확인하세요.")
    try:
        # The master writer publishes via rename. One read sees a complete generation,
        # including while a background fetch or renderer holds the writer's lock.
        return workspace.read_object(path)["screens"]
    except FileNotFoundError:
        return {}


def snapshot(root, screen_ids: list[str]) -> dict[str, int]:
    """Return versions of known, currently available team screens explicitly requested."""
    if not screen_ids:
        return {}
    screens = _screens(root)
    pins = {}
    for key in screen_ids:
        if isinstance(key, str) and key.startswith("team/") and key in screens:
            history = screens[key]["history"]
            if history and history[-1]["states"]:
                pins[key] = history[-1]["version"]
    return pins


def _provenance(revision):
    return {field: revision[field] for field in ("source", "origin", "author", "date", "commit", "revision", "issue")
            if field in revision}


def _transitions(state):
    # Duplicate visible labels can be legitimate when the destination differs.
    return Counter((edge["action"], edge["to"]) for edge in state.get("transitions", []))


def _changes(prior, current):
    changes = []
    for key in sorted(prior.keys() | current.keys()):
        old, new = prior.get(key, {}), current.get(key, {})
        if new == old:
            continue
        state = new or old
        name = state["title"]
        context = dict(state=key, platform=state["platform"], logical_state=state["logical_state"])
        if not new or not old:
            kind = "state_added" if new else "state_removed"
            caption = "추가" if new else "삭제"
            hint = (f"{name} 상태의 진입 동작과 화면 표시를 검증하세요." if new else
                    f"{name} 상태로 이동하던 경로에서 남은 링크와 대체 동작을 확인하세요.")
            # Keep the actual raster/viewport available for visual comparison.
            changes.append(dict(context, kind=kind, summary=f"{name} 상태 {caption}", test_hint=hint,
                                before=old or None, after=new or None))
        else:
            fields = sorted(f for f in old.keys() | new.keys() if f != "transitions" and old.get(f) != new.get(f))
            if fields:
                labels = {"asset": "화면 이미지", "width": "화면 너비", "height": "화면 높이", "trigger": "진입 동작",
                          "title": "화면 제목", "id": "상태 ID", "status": "적용 상태"}
                summary = "·".join(labels.get(f, f) for f in fields)
                hint = (f'{name}에서 변경된 진입 동작을 실행해 목적 상태를 확인하세요.' if "trigger" in fields else
                        f'{name} 상태를 같은 조건에서 열고 변경 항목({summary})을 최신 원본과 대조하세요.')
                changes.append(dict(context, kind="state_changed", summary=f"{name} · {summary} 변경", test_hint=hint,
                                    before={f: old.get(f) for f in fields}, after={f: new.get(f) for f in fields}))
        before, after = _transitions(old), _transitions(new)
        removed, inserted = before - after, after - before
        for action in sorted({a for a, _ in removed} & {a for a, _ in inserted}):
            old_edges = [edge for edge in removed.elements() if edge[0] == action]
            new_edges = [edge for edge in inserted.elements() if edge[0] == action]
            if len(old_edges) == len(new_edges) == 1:
                old_to, new_to = old_edges[0][1], new_edges[0][1]
                del removed[old_edges[0]], inserted[new_edges[0]]
                changes.append(dict(context, kind="transition_changed",
                                    summary=f"{action} 이동 목적지 변경 · {old_to} → {new_to}",
                                    test_hint=f"{name}에서 ‘{action}’ 후 {new_to}에 도달하는지 검증하세요.",
                                    before=dict(action=action, to=old_to), after=dict(action=action, to=new_to)))
        for added, delta in ((False, removed), (True, inserted)):
            for action, destination in sorted(delta.elements()):
                edge = dict(action=action, to=destination)
                caption = "추가" if added else "삭제"
                hint = (f'{name}에서 ‘{action}’ 후 {destination}에 도달하는지 검증하세요.' if added else
                        f'{name}에서 ‘{action}’이 이전 목적지 {destination}로 잘못 연결되는지 확인하세요.')
                changes.append(dict(context, kind="transition_added" if added else "transition_removed",
                                    summary=f"{action} → {destination} 이동 {caption}", test_hint=hint,
                                    before=None if added else edge, after=edge if added else None))
    return changes


def compare(root, pins: dict[str, int]) -> list[dict]:
    """Report changes since each pin without changing the pin or the design index."""
    if not pins:
        return []
    screens = _screens(root)
    result = []
    for key, number in pins.items():
        if not isinstance(key, str) or not key.startswith("team/") or key not in screens:
            continue
        screen = screens[key]
        history = screen["history"]
        if not history:
            continue
        latest = history[-1]
        if type(number) is not int or number < 1:
            raise ValueError(f"{key}의 기준 버전은 양의 정수여야 합니다.")
        if number == latest["version"]:
            continue
        prior = next((rev for rev in history if rev["version"] == number), None)
        if prior is None:
            raise ValueError(f"{key}의 기준 시안 v{number} 이력을 확인할 수 없습니다.")
        result.append(dict(screen_id=key, label=screen["label"], from_version=number, to_version=latest["version"],
                           changes=_changes(prior["states"], latest["states"]),
                           from_provenance=_provenance(prior), provenance=_provenance(latest)))
    return result
