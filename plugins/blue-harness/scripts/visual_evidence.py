"""사전 승인된 표현 변경의 실제 구현 전후 캡처를 QA 증거로 보관한다."""
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import tempfile

import ui_review
import workspace

PROMPT = """사전 승인된 표현 변경의 실제 구현 전후 근거를 visual_evidence.directory에 남긴다.
구현자는 편집 전에 ui_capture.py를 실행한다. 실제 변경 전 제품은 단일 작업의 working_directory, 병렬 작업의 source_directory다.
--source에는 실제 제품 폴더, --file에는 영향을 받는 상대 소스 경로를 지정한다. 정적 페이지는 --html <원본>, 실행 화면은 -- <실제 PNG 캡처 명령>을 쓴다.
--output은 근거 폴더 안에 둔다. 생성된 이미지/HTML과 같은 이름의 .capture.json을 한 쌍으로 보관한다. 전후에 같은 데이터·상태·뷰포트·캡처 도구를 사용한다.
QA는 병렬 결과가 합쳐진 최종 제품을 같은 조건으로 직접 캡처해 확인한다. 재작업 시 원본 before를 유지하고 after는 새 이름으로 다시 캡처한다.
visual-evidence.json은 근거 폴더에 저장한다. 예시는 {"rule_id":"허용된 규칙 ID","interaction_unchanged":true,"checks":{"지정된 각 점검 문구":"실제 관찰 결과"},"states":[{"screen_id":"설계에서 지정한 화면 ID","state_id":"default","platform":"mobile-web","viewport":[390,844],"pixel_ratio":1,"before":"before.png","after":"after-v1.png","regions":[[5,20,35,8]],"observation":"어느 요소가 어떻게 달라졌는지"}]}다.
파일명은 visual_evidence.directory 기준 상대 경로이고 regions는 변경된 영역의 백분율 x,y,너비,높이다. 모든 영향 화면과 실제 검사 항목을 포함한다.
새 화면·상태·동작·권한·정책·오류 흐름 변경, 승인 범위 밖의 수정 또는 원본 캡처 불가를 발견하면 중단하고 전체 UI 시안 비교와 사용자 승인을 요청한다."""
PROMPT += "\n캡처 도구 경로 · " + str(Path(__file__).with_name("ui_capture.py").resolve())


def baseline(folder, files):
    """Capture the preflight hashes of existing product files before implementation."""
    folder = Path(folder).resolve()
    if (not isinstance(files, list) or not files
            or any(not isinstance(name, str) or Path(name).as_posix() != name for name in files)
            or len(set(files)) != len(files)):
        raise ValueError("사전 승인 표현 변경에 실제 프로젝트의 고유한 상대 파일 목록이 필요합니다.")
    result = {}
    for name in files:
        path = ui_review.local_file(folder, name)
        h = sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                h.update(chunk)
        result[name] = h.hexdigest()
    return result


def evidence_dir(root, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:._-]{0,159}", run_id):
        raise ValueError("화면 근거의 실행 ID를 확인하세요.")
    folder = workspace.state_dir(Path(root).resolve()) / "runtime/visual-evidence" / run_id
    if folder != folder.resolve():
        raise ValueError("화면 근거 경로에 심볼릭 링크를 사용할 수 없습니다.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def _captured(folder, filename, source, viewport, ratio, pinned, current):
    if Path(filename).suffix.lower() not in (".html", ".png"):
        raise ValueError("화면 근거에는 ui_capture.py로 생성한 PNG 또는 정적 HTML이 필요합니다.")
    data, size = ui_review.capture(folder, filename, viewport)
    png = filename.lower().endswith(".png")
    if png and any(abs(px - unit * ratio) > 1 for px, unit in zip(size, viewport)):
        raise ValueError("PNG의 실제 크기가 기록한 뷰포트·배율과 일치하지 않습니다.")
    receipt_path = ui_review.local_file(folder, str(Path(filename).with_suffix(".capture.json")))
    receipt = workspace.read_object(receipt_path)
    hashes = receipt.get("files")
    tool = ui_review.required(receipt, "tool")
    if (receipt.get("source") != str(source) or receipt.get("sha256") != ui_review.digest(data)
            or not isinstance(hashes, dict) or not hashes):
        raise ValueError("캡처 영수증의 실제 소스·파일·콘텐츠 해시를 확인하세요.")
    # Unchanged dependencies outside the preflight list must still match the final tree.
    for name, value in hashes.items():
        if name not in current:
            current.update(baseline(source, [name]))
        if value != pinned.get(name, current[name]):
            raise ValueError(f"캡처 시점의 소스 해시가 일치하지 않습니다. 다시 캡처하세요: {name}")
    return data, size, tool, hashes


def publish(root, run, source, manifest_dir):
    """Verify the approved rule, source snapshots and actual captures, then archive the board."""
    change = run.get("ui_change") or {}
    if change.get("level") != "visual" or not change.get("rule_id") or not change.get("approved_rule"):
        raise ValueError("사전 승인 범위를 확인할 수 없습니다. 전체 UI 시안 비교와 사용자 승인이 필요합니다.")
    original = run.get("visual_baseline")
    files = change.get("files")
    if (not isinstance(original, dict) or not original or not isinstance(files, list)
            or not all(isinstance(name, str) for name in files) or set(original) != set(files)
            or any(not isinstance(h, str) or not re.fullmatch(r"[a-f0-9]{64}", h) for h in original.values())):
        raise ValueError("구현 전에 보존한 소스 스냅샷이 필요합니다. 전체 UI 시안 비교를 요청하세요.")
    folder = evidence_dir(root, run["id"])
    staging = Path(manifest_dir).absolute()
    if staging.resolve() != staging or (staging != folder and folder not in staging.parents):
        raise ValueError("현재 실행에 배정된 화면 근거 폴더에서 QA 결과를 읽어야 합니다.")
    spec = workspace.read_object(ui_review.local_file(staging, "visual-evidence.json"))
    if spec.get("rule_id") != change["rule_id"] or spec.get("interaction_unchanged") is not True:
        raise ValueError("승인 규칙 또는 UX 동작 범위가 달라졌습니다. 전체 UI 시안 비교와 사용자 승인이 필요합니다.")
    checks = spec.get("checks")
    if (not isinstance(checks, dict) or set(checks) != set(change["checks"])
            or not all(isinstance(value, str) and value.strip() for value in checks.values())):
        raise ValueError("모든 사전 점검 항목에 QA의 실제 관찰 결과가 필요합니다.")
    states = spec.get("states")
    if (not isinstance(states, list) or not states or not all(isinstance(s, dict) for s in states)
            or {ui_review.required(s, "screen_id") for s in states} != set(change["screens"])):
        raise ValueError("사전 점검에서 지정한 모든 화면의 실제 전후 캡처가 필요합니다.")
    source = Path(source).resolve()
    final = baseline(source, change["files"])
    if original == final:
        raise ValueError("사전 점검 시점과 최종 소스가 같습니다. 실제 구현 변경을 확인하세요.")
    current = dict(final)
    covered, keys = set(), set()
    sections, receipts = [], []
    changed = False
    for state in states:
        screen = ui_review.required(state, "screen_id")
        state_id = ui_review.required(state, "state_id")
        platform = ui_review.required(state, "platform")
        viewport, ratio = state.get("viewport"), state.get("pixel_ratio", 1)
        key = (screen, state_id, platform, tuple(viewport) if isinstance(viewport, list) else ())
        if (platform not in ui_review.PLATFORMS or not isinstance(viewport, list) or len(viewport) != 2
                or not all(type(x) is int and 0 < x <= 12000 for x in viewport)
                or type(ratio) not in (float, int) or not 0 < ratio <= 10 or key in keys):
            raise ValueError("각 화면·상태·플랫폼에 고유한 실제 뷰포트와 배율이 필요합니다.")
        keys.add(key)
        before, left_size, left_tool, left = _captured(folder, ui_review.required(state, "before"), source,
                                                     viewport, ratio, original, current)
        after, size, right_tool, right = _captured(folder, ui_review.required(state, "after"), source,
                                                 viewport, ratio, final, current)
        if (left_size != size or left_tool != right_tool or left.keys() != right.keys()
                or not original.keys() & left.keys() or before.startswith(b"\x89PNG") != after.startswith(b"\x89PNG")):
            raise ValueError("같은 실제 소스 범위·캡처 도구·형식·크기로 구현 전후 화면을 수집하세요.")
        covered.update(left)
        changed |= before != after
        regions = state.get("regions")
        if not isinstance(regions, list) or not regions:
            raise ValueError("수정된 요소의 위치를 regions에 기록하세요.")
        title = " · ".join(map(escape, (screen, state_id, ui_review.PLATFORMS[platform])))
        observation = escape(ui_review.required(state, "observation"))
        sections.append(f"<section><h2>{title}</h2><p>{observation}</p><div class=pair>"
                        + ui_review.figure(before, "구현 전", [], left_size)
                        + ui_review.figure(after, "최종 제품", regions, size) + "</div></section>")
        receipts.append(dict(screen_id=screen, state_id=state_id, platform=platform, viewport=viewport,
                             pixel_ratio=ratio, tool=left_tool, before_sha256=ui_review.digest(before),
                             after_sha256=ui_review.digest(after), before_files=left, after_files=right))
    if not changed or not original.keys() <= covered:
        raise ValueError("실제 화면 차이와 변경 대상 전체의 캡처 근거를 확인하세요.")
    if baseline(source, list(current)) != current:
        raise ValueError("QA 근거를 확인하는 동안 최종 소스가 변경됐습니다. 다시 검증하세요.")
    checked = "".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in checks.items())
    details = escape(json.dumps(receipts, ensure_ascii=False, indent=2))
    rule = escape(change["rule_id"]) + " · " + escape(change["approved_rule"])
    task = escape(run["id"]) + (" · " + escape(run["work_issue"]) if run.get("work_issue") else "")
    html = ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; frame-src about:; '
            'img-src data:; font-src data:; style-src \'unsafe-inline\'"><title>실제 구현 전후 비교</title>'
            '<style>*{box-sizing:border-box}body{margin:2rem;font:16px/1.5 system-ui;color:#192235}'
            'section{border-top:1px solid #ccd1da;margin:2rem 0}.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem}'
            'figure{margin:0}.shot{position:relative}.shot img,.shot svg{display:block;width:100%}'
            '.shot iframe{border:0;pointer-events:none}.shot i{position:absolute;border:2px solid #d22;pointer-events:none}'
            'pre{white-space:pre-wrap;overflow-wrap:anywhere}@media(max-width:640px){.pair{grid-template-columns:1fr}}</style>'
            f'<main><h1>실제 구현 전후 비교</h1><p>{task}</p><p>{rule}</p><dl>{checked}</dl>'
            + ''.join(sections) + f'<details><summary>원본과 최종 캡처 근거</summary><pre>{details}</pre></details></main></html>').encode()
    revision = ui_review.digest(html)
    target = folder.parent.parent / "ui-reviews" / ui_review.digest(run["id"].encode()) / revision / "comparison.html"
    if target.resolve() != target:
        raise ValueError("화면 근거 보관 경로를 확인하세요.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        stream.write(html)
    Path(stream.name).replace(target)
    return dict(path=str(target), revision=revision, rule_id=change["rule_id"], screens=sorted(set(change["screens"])),
                states=len(states), source_files=current, design_scope=spec.get("design_scope", {}))

def archive(root, db, run, report):
    """Publish a verified QA board to the issue index and track mapped team screens once."""
    import team_design
    import ui_policy
    from workflow import store_run_issue

    revision = report["revision"]
    if not re.fullmatch(r"[0-9a-f]{64}", revision):
        raise ValueError("검증된 화면 근거의 SHA-256을 확인하세요.")
    boards = workspace.state_dir(root) / "runtime/ui-reviews"
    relative = Path(ui_review.digest(run["id"].encode())) / revision / "comparison.html"
    target = ui_review.local_file(boards, relative.as_posix())
    if str(target) != report["path"] or ui_review.digest(target.read_bytes()) != revision:
        raise ValueError("현재 실행에서 검증된 화면 근거 파일을 확인하세요.")
    owner = workspace.local_path(root, run["project"], directory=True)
    policy = ui_policy.settings(root, owner)
    if policy["preapproved_rules"].get(report["rule_id"]) != run["ui_change"]["approved_rule"]:
        raise ValueError("구현 전 승인 규칙이 변경되었습니다. 전체 UI 시안 비교와 사용자 승인이 필요합니다.")
    mappings = policy.get("mappings", [])
    if not isinstance(mappings, list):
        raise ValueError("ui_review.mappings에 화면과 팀 시안의 매핑 목록이 필요합니다.")
    targets = {}
    for item in mappings:
        if isinstance(item, dict) and item.get("screen_id") in report["screens"]:
            name = item.get("design")
            if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError("화면에 연결한 팀 시안 상대 경로를 확인하세요.")
            targets[item["screen_id"]] = name
    with db:
        if run.get("work_issue"):
            store_run_issue(db, run["id"], run["work_issue"], "assigned")
        db.execute("INSERT OR IGNORE INTO ui_reviews VALUES(?,?,?,?,?)",
                   (run["id"], revision, revision, relative.as_posix(), "구현 전후 검증"))
        if targets and not team_design.latest(db, run["id"], revision):
            hashes = {name: ui_review.digest(ui_review.local_file(root,name).read_bytes())
                      if (root/name).is_file() else "" for name in targets.values()}
            change = run["ui_change"]
            requirement = team_design.scope(root, hashes, report.get("design_scope"),
                                            " · ".join([change["approved_rule"], *change["checks"]]))
            team_design.record_scope(root, db, run["id"], revision, targets, requirement, run.get("work_issue"), visual=True)
    return report
